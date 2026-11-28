"""Trainer management: profiles, account linking, status, availability, time off, member links
and workload statistics (Milestone 5).

Rules
* Every query is scoped to the caller's gym (and RLS enforces it again in the database).
* Trainers log in with the existing authentication: a trainer profile is linked to a staff
  membership with role "trainer", either immediately (an existing trainer login with the same
  email) or when the trainer accepts a staff invitation sent for the profile.
* Managing trainers needs `trainers:manage`; a trainer may additionally edit their own
  availability and time off. Linking trainers to members is a manager decision only.
* History is kept: status changes go to trainer_status_events, member links are ended (not
  deleted), and every change is audited.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import String, case, cast, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.rbac import GymRole, Permission
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AuditAction,
    EmploymentStatus,
    GymMembership,
    InvitationStatus,
    Member,
    MembershipStatus,
    MemberStatus,
    SessionStatus,
    StaffInvitation,
    TrainerAvailability,
    TrainerMember,
    TrainerMemberStatus,
    TrainerPhoto,
    TrainerProfile,
    TrainerStatusEvent,
    TrainerTimeOff,
    TrainingSession,
    User,
    WorkoutAssignment,
)
from app.services import invitations as invitation_service
from app.services.audit import record_audit_event
from app.services.members import (
    MAX_PHOTO_BYTES,
    InvalidPhotoError,
    detect_image_type,
    get_member,
)
from app.services.tenancy import GymContext

PROFILE_FIELDS = (
    "full_name",
    "email",
    "phone",
    "specializations",
    "qualifications",
    "experience_years",
    "bio",
    "joining_date",
)
SORTS: dict[str, Any] = {
    "name": TrainerProfile.full_name.asc(),
    "-name": TrainerProfile.full_name.desc(),
    "joining_date": TrainerProfile.joining_date.asc().nulls_last(),
    "-joining_date": TrainerProfile.joining_date.desc().nulls_last(),
    "created_at": TrainerProfile.created_at.asc(),
    "-created_at": TrainerProfile.created_at.desc(),
}


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# --- Loading & authorization ----------------------------------------------------------------


async def get_trainer(
    db: AsyncSession, *, ctx: GymContext, trainer_id: uuid.UUID, for_update: bool = False
) -> TrainerProfile:
    stmt = select(TrainerProfile).where(
        TrainerProfile.id == trainer_id, TrainerProfile.gym_id == ctx.gym.id
    )
    if for_update:
        stmt = stmt.with_for_update()
    trainer = await db.scalar(stmt)
    if trainer is None:
        raise NotFoundError("Trainer not found.", code="trainer_not_found")
    return trainer


async def own_trainer_profile(db: AsyncSession, ctx: GymContext) -> TrainerProfile | None:
    return await db.scalar(
        select(TrainerProfile).where(
            TrainerProfile.gym_id == ctx.gym.id,
            TrainerProfile.membership_id == ctx.membership.id,
        )
    )


async def self_trainer(db: AsyncSession, ctx: GymContext) -> TrainerProfile:
    trainer = await own_trainer_profile(db, ctx)
    if trainer is None:
        raise NotFoundError(
            "Your account is not linked to a trainer profile in this gym.",
            code="trainer_profile_not_found",
        )
    return trainer


def is_own_profile(ctx: GymContext, trainer: TrainerProfile) -> bool:
    return trainer.membership_id is not None and trainer.membership_id == ctx.membership.id


def require_read(ctx: GymContext, trainer: TrainerProfile) -> None:
    if Permission.TRAINERS_READ not in ctx.permissions and not is_own_profile(ctx, trainer):
        raise PermissionDeniedError(
            "You can only view your own trainer profile.", code="insufficient_permissions"
        )


def require_schedule_edit(ctx: GymContext, trainer: TrainerProfile) -> None:
    """Availability/time off: managers, or the (active) trainer themself."""
    if Permission.TRAINERS_MANAGE in ctx.permissions:
        return
    if is_own_profile(ctx, trainer) and trainer.employment_status == EmploymentStatus.ACTIVE:
        return
    raise PermissionDeniedError(
        "You can only change your own availability.", code="insufficient_permissions"
    )


async def load_for_read(db: AsyncSession, ctx: GymContext, trainer_id: uuid.UUID) -> TrainerProfile:
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id)
    require_read(ctx, trainer)
    return trainer


# --- Presentation helpers -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AccountState:
    state: str
    membership_status: str | None = None
    invitation_status: str | None = None
    invitation_expires_at: datetime | None = None


async def account_states(
    db: AsyncSession, trainers: list[TrainerProfile]
) -> dict[uuid.UUID, AccountState]:
    membership_ids = [t.membership_id for t in trainers if t.membership_id]
    invitation_ids = [t.invitation_id for t in trainers if t.invitation_id and not t.membership_id]
    memberships = (
        {
            m.id: m
            for m in await db.scalars(
                select(GymMembership).where(GymMembership.id.in_(membership_ids))
            )
        }
        if membership_ids
        else {}
    )
    invitations = (
        {
            i.id: i
            for i in await db.scalars(
                select(StaffInvitation).where(StaffInvitation.id.in_(invitation_ids))
            )
        }
        if invitation_ids
        else {}
    )
    now = utcnow()
    states: dict[uuid.UUID, AccountState] = {}
    for trainer in trainers:
        membership = memberships.get(trainer.membership_id) if trainer.membership_id else None
        if membership is not None:
            states[trainer.id] = AccountState("linked", membership_status=membership.status)
            continue
        invitation = invitations.get(trainer.invitation_id) if trainer.invitation_id else None
        if invitation is not None:
            status = invitation.effective_status(now).value
            states[trainer.id] = AccountState(
                "invited" if status == InvitationStatus.PENDING.value else "not_linked",
                invitation_status=status,
                invitation_expires_at=invitation.expires_at,
            )
            continue
        states[trainer.id] = AccountState("not_linked")
    return states


async def active_member_counts(
    db: AsyncSession, gym_id: uuid.UUID, trainer_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not trainer_ids:
        return {}
    rows = await db.execute(
        select(TrainerMember.trainer_id, func.count())
        .where(
            TrainerMember.gym_id == gym_id,
            TrainerMember.trainer_id.in_(trainer_ids),
            TrainerMember.status == TrainerMemberStatus.ACTIVE.value,
        )
        .group_by(TrainerMember.trainer_id)
    )
    return {trainer_id: int(count) for trainer_id, count in rows}


# --- Listing --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TrainerQuery:
    q: str | None = None
    status: EmploymentStatus | None = None
    specialization: str | None = None
    sort: str = "name"
    limit: int = 50
    offset: int = 0


async def list_trainers(
    db: AsyncSession, *, ctx: GymContext, query: TrainerQuery
) -> tuple[list[TrainerProfile], int]:
    conditions: list[Any] = [TrainerProfile.gym_id == ctx.gym.id]
    if query.q:
        pattern = f"%{_escape_like(query.q.strip())}%"
        conditions.append(
            or_(
                TrainerProfile.full_name.ilike(pattern, escape="\\"),
                TrainerProfile.email.ilike(pattern, escape="\\"),
            )
        )
    if query.status:
        conditions.append(TrainerProfile.employment_status == query.status.value)
    if query.specialization:
        pattern = f"%{_escape_like(query.specialization.strip())}%"
        conditions.append(cast(TrainerProfile.specializations, String).ilike(pattern, escape="\\"))
    total = await db.scalar(select(func.count()).select_from(TrainerProfile).where(*conditions))
    rows = await db.scalars(
        select(TrainerProfile)
        .where(*conditions)
        .order_by(SORTS[query.sort], TrainerProfile.id)
        .limit(query.limit)
        .offset(query.offset)
    )
    return list(rows), int(total or 0)


# --- Create / update ------------------------------------------------------------------------


def _email_conflict() -> ConflictError:
    return ConflictError(
        "A trainer with this email address already exists in this gym.",
        code="trainer_email_taken",
    )


async def _existing_login(db: AsyncSession, gym_id: uuid.UUID, email: str) -> GymMembership | None:
    return await db.scalar(
        select(GymMembership)
        .join(User, User.id == GymMembership.user_id)
        .where(GymMembership.gym_id == gym_id, User.email == email)
    )


async def _check_linkable_login(db: AsyncSession, gym_id: uuid.UUID, login: GymMembership) -> None:
    if login.role != GymRole.TRAINER.value:
        raise ConflictError(
            f"This email address belongs to a {login.role} account in this gym; only trainer "
            "logins can be linked to a trainer profile.",
            code="email_belongs_to_other_role",
        )
    taken = await db.scalar(
        select(TrainerProfile.id).where(
            TrainerProfile.gym_id == gym_id, TrainerProfile.membership_id == login.id
        )
    )
    if taken is not None:
        raise ConflictError(
            "This trainer login is already linked to another profile.",
            code="trainer_account_already_linked",
        )


def _status_event(
    db: AsyncSession,
    trainer: TrainerProfile,
    *,
    from_status: str | None,
    to_status: str,
    reason: str | None,
    actor_user_id: uuid.UUID,
) -> None:
    db.add(
        TrainerStatusEvent(
            id=uuid.uuid4(),
            gym_id=trainer.gym_id,
            trainer_id=trainer.id,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            actor_user_id=actor_user_id,
            occurred_at=utcnow(),
        )
    )


async def create_trainer(
    db: AsyncSession, *, ctx: GymContext, data: dict[str, Any], meta: RequestMeta
) -> TrainerProfile:
    email = data["email"]
    login = await _existing_login(db, ctx.gym.id, email)
    if login is not None:
        await _check_linkable_login(db, ctx.gym.id, login)
    trainer = TrainerProfile(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        membership_id=login.id if login else None,
        employment_status=EmploymentStatus.ACTIVE.value,
        created_by_user_id=ctx.user.id,
        **{field: data.get(field) for field in PROFILE_FIELDS if field in data},
    )
    db.add(trainer)
    try:
        await db.flush()  # the status event references the profile
    except IntegrityError as exc:
        await db.rollback()
        raise _create_conflict(exc) from exc
    _status_event(
        db,
        trainer,
        from_status=None,
        to_status=EmploymentStatus.ACTIVE.value,
        reason="Profile created",
        actor_user_id=ctx.user.id,
    )
    record_audit_event(
        db,
        action=AuditAction.TRAINER_CREATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer.id,
        details={"linked_existing_account": login is not None},
    )
    if login is not None:
        record_audit_event(
            db,
            action=AuditAction.TRAINER_ACCOUNT_LINKED,
            meta=meta,
            actor_user_id=ctx.user.id,
            gym_id=ctx.gym.id,
            target_type="trainer",
            target_id=trainer.id,
            details={"membership_id": str(login.id), "via": "existing_login"},
        )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _create_conflict(exc) from exc
    return trainer


def _create_conflict(exc: IntegrityError) -> Exception:
    if violates_constraint(exc, "uq_trainer_profiles_gym_id_email"):
        return _email_conflict()
    if violates_constraint(exc, "uq_trainer_profiles_membership_id"):
        return ConflictError(
            "This trainer login is already linked to another profile.",
            code="trainer_account_already_linked",
        )
    return exc


async def update_trainer(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> TrainerProfile:
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id, for_update=True)
    if "full_name" in changes and changes["full_name"] is None:
        changes.pop("full_name")
    if "email" in changes:
        if changes["email"] is None or changes["email"] == trainer.email:
            changes.pop("email")
        elif trainer.membership_id is not None:
            raise ConflictError(
                "The email of a trainer with a linked login cannot be changed here; it is the "
                "login's email.",
                code="trainer_email_locked",
            )
        else:
            await _revoke_pending_invitation(db, ctx, trainer)
    for list_field in ("specializations", "qualifications"):
        if list_field in changes and changes[list_field] is None:
            changes[list_field] = []
    changed = [f for f in PROFILE_FIELDS if f in changes and getattr(trainer, f) != changes[f]]
    for field in changed:
        setattr(trainer, field, changes[field])
    if changed:
        record_audit_event(
            db,
            action=AuditAction.TRAINER_UPDATED,
            meta=meta,
            actor_user_id=ctx.user.id,
            gym_id=ctx.gym.id,
            target_type="trainer",
            target_id=trainer.id,
            details={"fields": changed},
        )
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if violates_constraint(exc, "uq_trainer_profiles_gym_id_email"):
                raise _email_conflict() from exc
            raise
    return trainer


# --- Invitations & account linking ----------------------------------------------------------


async def _revoke_pending_invitation(
    db: AsyncSession, ctx: GymContext, trainer: TrainerProfile
) -> None:
    if trainer.invitation_id is None:
        return
    now = utcnow()
    await db.execute(
        update(StaffInvitation)
        .where(
            StaffInvitation.id == trainer.invitation_id,
            StaffInvitation.status == InvitationStatus.PENDING.value,
        )
        .values(
            status=InvitationStatus.REVOKED.value,
            revoked_at=now,
            revoked_by_user_id=ctx.user.id,
            updated_at=now,
        )
    )


async def invite_trainer(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID,
    settings: Settings,
    meta: RequestMeta,
) -> tuple[StaffInvitation, str]:
    """Send a trainer-role staff invitation for this profile (the existing invitation
    machinery: 256-bit token, digest stored, expiry, email must match on acceptance)."""
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id)
    if trainer.membership_id is not None:
        raise ConflictError(
            "This trainer already has a linked login.", code="trainer_account_already_linked"
        )
    if trainer.employment_status != EmploymentStatus.ACTIVE.value:
        raise ConflictError("Only active trainers can be invited.", code="trainer_not_active")
    login = await _existing_login(db, ctx.gym.id, trainer.email)
    if login is not None:
        # The person already has a login here: link it instead of inviting.
        await _check_linkable_login(db, ctx.gym.id, login)
        raise ConflictError(
            "This email address already has a login in this gym.", code="already_member"
        )
    invitation, raw_token = await invitation_service.create_invitation(
        db,
        ctx=ctx,
        email=trainer.email,
        role=GymRole.TRAINER.value,
        meta=meta,
        settings=settings,
    )
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id, for_update=True)
    trainer.invitation_id = invitation.id
    record_audit_event(
        db,
        action=AuditAction.TRAINER_INVITED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer.id,
        details={"invitation_id": str(invitation.id)},
    )
    await db.commit()
    return invitation, raw_token


async def link_accepted_invitation(
    db: AsyncSession, *, invitation: StaffInvitation, membership: GymMembership, meta: RequestMeta
) -> None:
    """Called inside `accept_invitation` (same transaction, tenant = invitation's gym) when a
    trainer invitation is accepted: link the profile it was sent for. Plain trainer
    invitations sent from the staff page link a profile with the same email, if one exists
    and is not linked yet."""
    trainer = await db.scalar(
        select(TrainerProfile)
        .where(
            TrainerProfile.gym_id == invitation.gym_id,
            TrainerProfile.membership_id.is_(None),
            or_(
                TrainerProfile.invitation_id == invitation.id,
                TrainerProfile.email == invitation.email,
            ),
        )
        .order_by(case((TrainerProfile.invitation_id == invitation.id, 0), else_=1))
        .limit(1)
        .with_for_update()
    )
    if trainer is None:
        return
    trainer.membership_id = membership.id
    trainer.invitation_id = invitation.id
    if trainer.employment_status != EmploymentStatus.ACTIVE.value:
        membership.status = MembershipStatus.SUSPENDED.value
    record_audit_event(
        db,
        action=AuditAction.TRAINER_ACCOUNT_LINKED,
        meta=meta,
        actor_user_id=membership.user_id,
        gym_id=invitation.gym_id,
        target_type="trainer",
        target_id=trainer.id,
        details={"membership_id": str(membership.id), "via": "invitation"},
    )


# --- Status ---------------------------------------------------------------------------------


async def change_status(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID,
    status: EmploymentStatus,
    reason: str | None,
    meta: RequestMeta,
) -> TrainerProfile:
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id, for_update=True)
    if trainer.employment_status == status.value:
        raise ConflictError(
            f"The trainer is already {status.value}.", code="trainer_status_unchanged"
        )
    await apply_status(db, ctx=ctx, trainer=trainer, status=status, reason=reason, meta=meta)
    await db.commit()
    return trainer


async def apply_status(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer: TrainerProfile,
    status: EmploymentStatus,
    reason: str | None,
    meta: RequestMeta,
) -> None:
    """Change a (locked) profile's status with all side effects - login status, pending
    invitation, member links, history and audit - without committing. Shared by the trainer
    page and the staff page so the login and the profile never disagree."""
    previous = trainer.employment_status
    trainer.employment_status = status.value
    ended_links = 0
    if trainer.membership_id is not None:
        membership = await db.scalar(
            select(GymMembership).where(GymMembership.id == trainer.membership_id).with_for_update()
        )
        if membership is not None:
            membership.status = (
                MembershipStatus.ACTIVE.value
                if status is EmploymentStatus.ACTIVE
                else MembershipStatus.SUSPENDED.value
            )
    if status is not EmploymentStatus.ACTIVE:
        await _revoke_pending_invitation(db, ctx, trainer)
    if status is EmploymentStatus.INACTIVE:
        result = await db.execute(
            update(TrainerMember)
            .where(
                TrainerMember.trainer_id == trainer.id,
                TrainerMember.status == TrainerMemberStatus.ACTIVE.value,
            )
            .values(
                status=TrainerMemberStatus.ENDED.value,
                ended_at=utcnow(),
                end_reason="Trainer deactivated",
                updated_at=utcnow(),
            )
        )
        ended_links = int(getattr(result, "rowcount", 0) or 0)
    _status_event(
        db,
        trainer,
        from_status=previous,
        to_status=status.value,
        reason=reason,
        actor_user_id=ctx.user.id,
    )
    record_audit_event(
        db,
        action=AuditAction.TRAINER_STATUS_CHANGED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer.id,
        details={
            "from": previous,
            "to": status.value,
            "reason": reason,
            "member_links_ended": ended_links,
        },
    )


async def linked_profile(db: AsyncSession, membership_id: uuid.UUID) -> TrainerProfile | None:
    """The trainer profile linked to a staff login, locked for update."""
    return await db.scalar(
        select(TrainerProfile)
        .where(TrainerProfile.membership_id == membership_id)
        .with_for_update()
    )


async def status_history(
    db: AsyncSession, *, trainer: TrainerProfile
) -> list[tuple[TrainerStatusEvent, User | None]]:
    rows = await db.execute(
        select(TrainerStatusEvent, User)
        .outerjoin(User, User.id == TrainerStatusEvent.actor_user_id)
        .where(TrainerStatusEvent.trainer_id == trainer.id)
        .order_by(TrainerStatusEvent.occurred_at.desc(), TrainerStatusEvent.id)
    )
    return [(event, user) for event, user in rows]


# --- Photo ----------------------------------------------------------------------------------


async def set_photo(
    db: AsyncSession, *, ctx: GymContext, trainer_id: uuid.UUID, data: bytes, meta: RequestMeta
) -> TrainerProfile:
    if not data:
        raise InvalidPhotoError("The uploaded file is empty.")
    if len(data) > MAX_PHOTO_BYTES:
        raise InvalidPhotoError("Photos must be 2 MB or smaller.")
    content_type = detect_image_type(data)
    if content_type is None:
        raise InvalidPhotoError("Upload a JPEG, PNG or WebP image.")
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id, for_update=True)
    photo = await db.get(TrainerPhoto, trainer.id)
    if photo is None:
        photo = TrainerPhoto(trainer_id=trainer.id, gym_id=ctx.gym.id)
        db.add(photo)
    photo.content_type = content_type
    photo.size_bytes = len(data)
    photo.data = data
    photo.updated_at = utcnow()
    trainer.has_photo = True
    record_audit_event(
        db,
        action=AuditAction.TRAINER_PHOTO_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer.id,
        details={"content_type": content_type, "size_bytes": len(data)},
    )
    await db.commit()
    return trainer


async def get_photo(db: AsyncSession, *, trainer: TrainerProfile) -> TrainerPhoto:
    photo = await db.get(TrainerPhoto, trainer.id)
    if photo is None:
        raise NotFoundError("This trainer has no photo.", code="photo_not_found")
    return photo


async def delete_photo(
    db: AsyncSession, *, ctx: GymContext, trainer_id: uuid.UUID, meta: RequestMeta
) -> None:
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id, for_update=True)
    photo = await get_photo(db, trainer=trainer)
    await db.delete(photo)
    trainer.has_photo = False
    record_audit_event(
        db,
        action=AuditAction.TRAINER_PHOTO_REMOVED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer.id,
    )
    await db.commit()


# --- Availability & time off ----------------------------------------------------------------


async def get_availability(
    db: AsyncSession, *, trainer: TrainerProfile
) -> list[TrainerAvailability]:
    return list(
        await db.scalars(
            select(TrainerAvailability)
            .where(TrainerAvailability.trainer_id == trainer.id)
            .order_by(TrainerAvailability.weekday, TrainerAvailability.start_time)
        )
    )


async def replace_availability(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID,
    slots: list[dict[str, Any]],
    meta: RequestMeta,
) -> TrainerProfile:
    # Locking the profile serialises concurrent replacements of the same trainer's hours.
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id, for_update=True)
    require_schedule_edit(ctx, trainer)
    await db.execute(
        delete(TrainerAvailability).where(TrainerAvailability.trainer_id == trainer.id)
    )
    for slot in slots:
        db.add(
            TrainerAvailability(
                id=uuid.uuid4(),
                gym_id=ctx.gym.id,
                trainer_id=trainer.id,
                weekday=slot["weekday"],
                start_time=slot["start_time"],
                end_time=slot["end_time"],
            )
        )
    record_audit_event(
        db,
        action=AuditAction.TRAINER_AVAILABILITY_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer.id,
        details={"slots": len(slots), "self_service": is_own_profile(ctx, trainer)},
    )
    try:
        await db.commit()
    except IntegrityError as exc:  # pragma: no cover - the schema rejects overlaps first
        await db.rollback()
        if violates_constraint(exc, "ex_trainer_availability_no_overlap"):
            raise ConflictError("Availability slots overlap.", code="availability_overlap") from exc
        raise
    return trainer


async def list_time_off(
    db: AsyncSession, *, trainer: TrainerProfile, include_past: bool = False
) -> list[TrainerTimeOff]:
    conditions: list[Any] = [TrainerTimeOff.trainer_id == trainer.id]
    if not include_past:
        conditions.append(TrainerTimeOff.ends_at > utcnow())
    return list(
        await db.scalars(
            select(TrainerTimeOff).where(*conditions).order_by(TrainerTimeOff.starts_at)
        )
    )


async def add_time_off(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID,
    starts_at: datetime,
    ends_at: datetime,
    reason: str | None,
    meta: RequestMeta,
) -> TrainerTimeOff:
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id)
    require_schedule_edit(ctx, trainer)
    if ends_at <= utcnow():
        raise ConflictError("The unavailable period has already ended.", code="time_off_in_past")
    entry = TrainerTimeOff(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        trainer_id=trainer.id,
        starts_at=starts_at,
        ends_at=ends_at,
        reason=reason,
        created_by_user_id=ctx.user.id,
        created_at=utcnow(),
    )
    db.add(entry)
    record_audit_event(
        db,
        action=AuditAction.TRAINER_TIME_OFF_ADDED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer.id,
        details={
            "time_off_id": str(entry.id),
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
        },
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if violates_constraint(exc, "ex_trainer_time_off_no_overlap"):
            raise ConflictError(
                "This period overlaps another unavailable period of the trainer.",
                code="time_off_overlap",
            ) from exc
        raise
    return entry


async def remove_time_off(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID,
    time_off_id: uuid.UUID,
    meta: RequestMeta,
) -> None:
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id)
    require_schedule_edit(ctx, trainer)
    entry = await db.scalar(
        select(TrainerTimeOff).where(
            TrainerTimeOff.id == time_off_id, TrainerTimeOff.trainer_id == trainer.id
        )
    )
    if entry is None:
        raise NotFoundError("Unavailable period not found.", code="time_off_not_found")
    await db.delete(entry)
    record_audit_event(
        db,
        action=AuditAction.TRAINER_TIME_OFF_REMOVED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer.id,
        details={"starts_at": entry.starts_at.isoformat(), "ends_at": entry.ends_at.isoformat()},
    )
    await db.commit()


# --- Trainer-member links -------------------------------------------------------------------


async def list_links(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID | None = None,
    member_id: uuid.UUID | None = None,
    include_ended: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[tuple[TrainerMember, TrainerProfile, Member]], int]:
    conditions: list[Any] = [TrainerMember.gym_id == ctx.gym.id]
    if trainer_id:
        conditions.append(TrainerMember.trainer_id == trainer_id)
    if member_id:
        conditions.append(TrainerMember.member_id == member_id)
    if not include_ended:
        conditions.append(TrainerMember.status == TrainerMemberStatus.ACTIVE.value)
    total = await db.scalar(select(func.count()).select_from(TrainerMember).where(*conditions))
    rows = await db.execute(
        select(TrainerMember, TrainerProfile, Member)
        .join(TrainerProfile, TrainerProfile.id == TrainerMember.trainer_id)
        .join(Member, Member.id == TrainerMember.member_id)
        .where(*conditions)
        .order_by(
            case((TrainerMember.status == TrainerMemberStatus.ACTIVE.value, 0), else_=1),
            Member.full_name,
            TrainerMember.started_at.desc(),
        )
        .limit(limit)
        .offset(offset)
    )
    return [(link, trainer, member) for link, trainer, member in rows], int(total or 0)


async def link_member(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID,
    member_id: uuid.UUID,
    meta: RequestMeta,
) -> TrainerMember:
    trainer = await get_trainer(db, ctx=ctx, trainer_id=trainer_id)
    # get_member only finds members of the caller's gym, so cross-gym ids give 404.
    member = await get_member(db, ctx=ctx, member_id=member_id)
    if trainer.employment_status != EmploymentStatus.ACTIVE.value:
        raise ConflictError(
            "Members can only be assigned to active trainers.", code="trainer_not_active"
        )
    if member.status != MemberStatus.ACTIVE.value:
        raise ConflictError("Only active members can be assigned.", code="member_not_active")
    duplicate = ConflictError(
        "This member is already assigned to this trainer.", code="member_already_linked"
    )
    exists = await db.scalar(
        select(TrainerMember.id).where(
            TrainerMember.trainer_id == trainer.id,
            TrainerMember.member_id == member.id,
            TrainerMember.status == TrainerMemberStatus.ACTIVE.value,
        )
    )
    if exists is not None:
        raise duplicate
    now = utcnow()
    link = TrainerMember(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        trainer_id=trainer.id,
        member_id=member.id,
        status=TrainerMemberStatus.ACTIVE.value,
        started_at=now,
        created_by_user_id=ctx.user.id,
    )
    db.add(link)
    record_audit_event(
        db,
        action=AuditAction.TRAINER_MEMBER_LINKED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer.id,
        details={"member_id": str(member.id), "link_id": str(link.id)},
    )
    try:
        await db.commit()
    except IntegrityError as exc:  # concurrent duplicate
        await db.rollback()
        if violates_constraint(exc, "uq_trainer_members_active_pair"):
            raise duplicate from exc
        raise
    return link


async def end_link(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID,
    link_id: uuid.UUID,
    reason: str,
    meta: RequestMeta,
) -> TrainerMember:
    link = await db.scalar(
        select(TrainerMember)
        .where(
            TrainerMember.id == link_id,
            TrainerMember.trainer_id == trainer_id,
            TrainerMember.gym_id == ctx.gym.id,
        )
        .with_for_update()
    )
    if link is None:
        raise NotFoundError("Assignment not found.", code="trainer_member_link_not_found")
    if link.status != TrainerMemberStatus.ACTIVE.value:
        raise ConflictError("This assignment has already ended.", code="link_already_ended")
    link.status = TrainerMemberStatus.ENDED.value
    link.ended_at = utcnow()
    link.end_reason = reason
    record_audit_event(
        db,
        action=AuditAction.TRAINER_MEMBER_UNLINKED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="trainer",
        target_id=trainer_id,
        details={"member_id": str(link.member_id), "link_id": str(link.id), "reason": reason},
    )
    await db.commit()
    return link


async def trainer_manages_member(
    db: AsyncSession, *, gym_id: uuid.UUID, trainer_id: uuid.UUID, member_id: uuid.UUID
) -> bool:
    """Used by later stages: may this trainer coach this member right now?"""
    found = await db.scalar(
        select(TrainerMember.id).where(
            TrainerMember.gym_id == gym_id,
            TrainerMember.trainer_id == trainer_id,
            TrainerMember.member_id == member_id,
            TrainerMember.status == TrainerMemberStatus.ACTIVE.value,
        )
    )
    return found is not None


# --- Statistics -----------------------------------------------------------------------------


async def stats(db: AsyncSession, *, trainer: TrainerProfile) -> dict[str, Any]:
    now = utcnow()
    week = now + timedelta(days=7)
    month_ago = now - timedelta(days=30)
    s = TrainingSession
    scheduled = s.status == SessionStatus.SCHEDULED.value
    row = (
        await db.execute(
            select(
                func.count().filter(scheduled, s.starts_at >= now),
                func.count().filter(scheduled, s.starts_at >= now, s.starts_at < week),
                func.coalesce(
                    func.sum(func.extract("epoch", s.ends_at - s.starts_at)).filter(
                        scheduled, s.starts_at >= now, s.starts_at < week
                    ),
                    0,
                ),
                func.count().filter(
                    s.status == SessionStatus.COMPLETED.value, s.starts_at >= month_ago
                ),
                func.count().filter(
                    s.status == SessionStatus.NO_SHOW.value, s.starts_at >= month_ago
                ),
                func.count().filter(
                    s.status == SessionStatus.CANCELLED.value, s.starts_at >= month_ago
                ),
                func.count().filter(s.status == SessionStatus.COMPLETED.value),
            ).where(s.trainer_id == trainer.id)
        )
    ).one()
    members = await active_member_counts(db, trainer.gym_id, [trainer.id])
    assignments = await db.scalar(
        select(func.count()).where(
            WorkoutAssignment.trainer_id == trainer.id, WorkoutAssignment.status == "active"
        )
    )
    slots = await get_availability(db, trainer=trainer)
    weekly_minutes = sum(
        (s.end_time.hour * 60 + s.end_time.minute) - (s.start_time.hour * 60 + s.start_time.minute)
        for s in slots
    )
    return {
        "employment_status": trainer.employment_status,
        "active_members": members.get(trainer.id, 0),
        "upcoming_sessions": int(row[0]),
        "sessions_next_7_days": int(row[1]),
        "booked_hours_next_7_days": round(float(row[2]) / 3600, 2),
        "completed_sessions_30_days": int(row[3]),
        "no_show_sessions_30_days": int(row[4]),
        "cancelled_sessions_30_days": int(row[5]),
        "completed_sessions_total": int(row[6]),
        "active_workout_assignments": int(assignments or 0),
        "weekly_available_hours": round(weekly_minutes / 60, 2),
    }


async def next_sessions(
    db: AsyncSession, *, trainer: TrainerProfile, limit: int = 5
) -> list[tuple[TrainingSession, Member]]:
    rows = await db.execute(
        select(TrainingSession, Member)
        .join(Member, Member.id == TrainingSession.member_id)
        .where(
            TrainingSession.trainer_id == trainer.id,
            TrainingSession.status == SessionStatus.SCHEDULED.value,
            TrainingSession.starts_at >= utcnow(),
        )
        .order_by(TrainingSession.starts_at)
        .limit(limit)
    )
    return [(session, member) for session, member in rows]
