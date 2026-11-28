"""Training notifications (Milestone 5): event notifications and scheduled reminders.

Delivery model (reuses the existing `notifications` table)
* In-app notifications are personal: `audience = 'member'` rows belong to one member (shown in
  their app inbox only if they have a member-app login), `audience = 'staff'` rows with
  `recipient_user_id` belong to one staff user (e.g. the trainer). The gym-wide staff inbox
  keeps showing only untargeted staff rows.
* Emails go only to members with recorded consent (MemberNotificationPreference) when the gym
  enabled email reminders; they are queued as pending rows and delivered - with retries up to
  MAX_ATTEMPTS - by the Celery jobs. Staff get in-app notifications only.
* Every notification has a dedupe key; (gym, channel, dedupe_key) is unique and inserts use
  ON CONFLICT DO NOTHING, so events and scheduler runs can repeat without duplicates.
* Event notifications are written inside a SAVEPOINT just before the business commit: they
  commit atomically with the change, and if writing them fails the savepoint is rolled back,
  the error is logged and the business transaction continues (never blocked).
* Scheduled reminders run per gym under that gym's RLS context, in its time zone.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.money import format_amount
from app.db.base import utcnow
from app.models import (
    AssignmentStatus,
    Gym,
    GymMembership,
    Member,
    MemberNotificationPreference,
    MemberSubscription,
    Notification,
    NotificationChannel,
    NotificationKind,
    NotificationStatus,
    Payment,
    PaymentRecordStatus,
    SessionStatus,
    TrainerProfile,
    TrainingSession,
    WorkoutAssignment,
    WorkoutLog,
    WorkoutLogStatus,
    WorkoutPlanVersion,
)
from app.services import billing

logger = logging.getLogger(__name__)

SESSION_REMINDER_WINDOW = timedelta(hours=24)
OUTCOME_REMINDER_AFTER = timedelta(hours=1)
WORKOUT_REMINDER_HOURS = (7, 20)  # gym-local hours during which workout reminders are sent
MEMBERSHIP_NOTICE_DAYS = 7
PAYMENT_LOOKBACK = timedelta(days=3)


@dataclass(frozen=True, slots=True)
class Note:
    kind: NotificationKind
    dedupe_key: str
    subject: str
    body: str
    related_type: str | None = None
    related_id: uuid.UUID | None = None
    member: Member | None = None  # member audience (in-app if they have an app login)
    recipient_user_id: uuid.UUID | None = None  # staff audience, one user
    email: bool = True  # also email the member (consent permitting)


# --- Formatting -----------------------------------------------------------------------------


def local_time(moment: datetime, gym: Gym) -> str:
    return moment.astimezone(ZoneInfo(gym.timezone)).strftime("%a %d %b %Y, %H:%M")


# --- Recipients -----------------------------------------------------------------------------


async def member_has_app(db: AsyncSession, gym_id: uuid.UUID, member_id: uuid.UUID) -> bool:
    return (
        await db.scalar(
            select(GymMembership.id).where(
                GymMembership.gym_id == gym_id, GymMembership.member_id == member_id
            )
        )
    ) is not None


async def trainer_user_id(db: AsyncSession, trainer_id: uuid.UUID | None) -> uuid.UUID | None:
    if trainer_id is None:
        return None
    return await db.scalar(
        select(GymMembership.user_id)
        .join(TrainerProfile, TrainerProfile.membership_id == GymMembership.id)
        .where(TrainerProfile.id == trainer_id)
    )


async def _email_allowed(db: AsyncSession, gym_id: uuid.UUID, member: Member) -> bool:
    if not member.email:
        return False
    settings = await billing.get_settings(db, gym_id)
    if not settings.email_reminders_enabled:
        return False
    consent = await db.scalar(
        select(MemberNotificationPreference.email_reminders).where(
            MemberNotificationPreference.member_id == member.id
        )
    )
    return bool(consent)


# --- Writing --------------------------------------------------------------------------------


async def _insert(db: AsyncSession, values: dict[str, Any]) -> bool:
    stmt = (
        insert(Notification)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["gym_id", "channel", "dedupe_key"])
        .returning(Notification.id)
    )
    return (await db.execute(stmt)).scalar_one_or_none() is not None


async def write(db: AsyncSession, gym_id: uuid.UUID, notes: list[Note]) -> int:
    """Insert notifications (deduplicated). Returns the number of new rows."""
    created = 0
    now = utcnow()
    for note in notes:
        # Dedupe keys are per recipient: one event may notify both a member and a trainer.
        member_key = f"{note.dedupe_key}:m"[:150]
        staff_key = f"{note.dedupe_key}:u:{note.recipient_user_id}"[:150]
        base: dict[str, Any] = {
            "gym_id": gym_id,
            "kind": note.kind.value,
            "subject": note.subject[:200],
            "body": note.body,
            "related_type": note.related_type,
            "related_id": note.related_id,
            "attempts": 0,
            "created_at": now,
        }
        if note.member is not None:
            if await member_has_app(db, gym_id, note.member.id) and await _insert(
                db,
                {
                    **base,
                    "id": uuid.uuid4(),
                    "member_id": note.member.id,
                    "audience": "member",
                    "dedupe_key": member_key,
                    "channel": NotificationChannel.IN_APP.value,
                    "status": NotificationStatus.SENT.value,
                    "sent_at": now,
                },
            ):
                created += 1
            if (
                note.email
                and await _email_allowed(db, gym_id, note.member)
                and await _insert(
                    db,
                    {
                        **base,
                        "id": uuid.uuid4(),
                        "member_id": note.member.id,
                        "audience": "member",
                        "dedupe_key": member_key,
                        "channel": NotificationChannel.EMAIL.value,
                        "status": NotificationStatus.PENDING.value,
                        "recipient": note.member.email,
                    },
                )
            ):
                created += 1
        if note.recipient_user_id is not None and await _insert(
            db,
            {
                **base,
                "id": uuid.uuid4(),
                "audience": "staff",
                "dedupe_key": staff_key,
                "recipient_user_id": note.recipient_user_id,
                "channel": NotificationChannel.IN_APP.value,
                "status": NotificationStatus.SENT.value,
                "sent_at": now,
            },
        ):
            created += 1
    return created


async def publish(db: AsyncSession, gym_id: uuid.UUID, notes: list[Note]) -> None:
    """Write event notifications in a savepoint of the caller's (uncommitted) transaction.
    Failures are logged and never propagate to the business operation."""
    if not notes:
        return
    try:
        async with db.begin_nested():
            await write(db, gym_id, notes)
    except Exception:  # never block the business change because of a notification
        logger.exception(
            "Could not record %d notification(s) of kind %s", len(notes), notes[0].kind.value
        )


# --- Event builders -------------------------------------------------------------------------


async def session_notes(
    db: AsyncSession,
    gym: Gym,
    session: TrainingSession,
    event: str,
    *,
    by_member: bool,
    by_trainer_user_id: uuid.UUID | None = None,
    reason: str | None = None,
) -> list[Note]:
    """Notify the other party of a session event."""
    member = await db.get(Member, session.member_id)
    trainer = await db.get(TrainerProfile, session.trainer_id)
    if member is None or trainer is None:
        return []
    when = local_time(session.starts_at, gym)
    trainer_user = await trainer_user_id(db, trainer.id)
    key = f"session:{session.id}:{event}:{session.starts_at.isoformat()}"
    notes: list[Note] = []

    def for_member(kind: NotificationKind, subject: str, body: str) -> None:
        notes.append(Note(kind, key, subject, body, "training_session", session.id, member=member))

    def for_trainer(kind: NotificationKind, subject: str, body: str) -> None:
        if trainer_user and trainer_user != by_trainer_user_id:
            notes.append(
                Note(
                    kind,
                    key,
                    subject,
                    body,
                    "training_session",
                    session.id,
                    recipient_user_id=trainer_user,
                    email=False,
                )
            )

    if event == "booked":
        if by_member:
            for_trainer(
                NotificationKind.SESSION_CONFIRMATION_REQUESTED,
                f"Please confirm: {member.full_name}, {when}",
                f"{member.full_name} requested a session on {when}. Please confirm it.",
            )
        else:
            for_member(
                NotificationKind.SESSION_BOOKED,
                f"Session booked: {when}",
                f"Your personal-training session with {trainer.full_name} is booked for {when}.",
            )
            for_trainer(
                NotificationKind.SESSION_BOOKED,
                f"New session: {member.full_name}, {when}",
                f"A session with {member.full_name} was booked for {when}.",
            )
    elif event == "confirmed":
        for_member(
            NotificationKind.SESSION_CONFIRMED,
            f"Session confirmed: {when}",
            f"{trainer.full_name} confirmed your session on {when}.",
        )
    elif event == "rescheduled":
        if by_member:
            for_trainer(
                NotificationKind.SESSION_CONFIRMATION_REQUESTED,
                f"Please confirm new time: {member.full_name}, {when}",
                f"{member.full_name} moved their session to {when}. Please confirm it.",
            )
        else:
            for_member(
                NotificationKind.SESSION_RESCHEDULED,
                f"Session moved to {when}",
                f"Your session with {trainer.full_name} now starts {when}.",
            )
            for_trainer(
                NotificationKind.SESSION_RESCHEDULED,
                f"Session moved: {member.full_name}",
                f"The session with {member.full_name} now starts {when}.",
            )
    elif event == "cancelled":
        detail = f" Reason: {reason}" if reason else ""
        if by_member:
            for_trainer(
                NotificationKind.SESSION_CANCELLED,
                f"Cancelled: {member.full_name}, {when}",
                f"{member.full_name} cancelled the session on {when}.{detail}",
            )
        else:
            for_member(
                NotificationKind.SESSION_CANCELLED,
                f"Session cancelled: {when}",
                f"Your session with {trainer.full_name} on {when} was cancelled.{detail}",
            )
            for_trainer(
                NotificationKind.SESSION_CANCELLED,
                f"Cancelled: {member.full_name}, {when}",
                f"The session with {member.full_name} on {when} was cancelled.{detail}",
            )
    elif event == "no_show":
        for_member(
            NotificationKind.SESSION_MISSED,
            f"Missed session: {when}",
            f"You were marked as absent for your session with {trainer.full_name} on {when}. "
            "Contact the gym if this is wrong.",
        )
    return notes


async def assignment_notes(
    db: AsyncSession, assignment: WorkoutAssignment, version: WorkoutPlanVersion
) -> list[Note]:
    member = await db.get(Member, assignment.member_id)
    if member is None:
        return []
    return [
        Note(
            NotificationKind.WORKOUT_ASSIGNED,
            f"assignment:{assignment.id}:assigned",
            f"New workout plan: {version.name}",
            f"You have a new workout plan, {version.name}, from {assignment.start_date:%d %b %Y} "
            f"to {assignment.end_date:%d %b %Y}.",
            "workout_assignment",
            assignment.id,
            member=member,
        )
    ]


async def plan_update_notes(
    db: AsyncSession, plan_id: uuid.UUID, name: str, version: int
) -> list[Note]:
    """A new version was published: tell the trainers of open assignments on older versions
    (assignments never change by themselves, so a trainer decides whether to reassign)."""
    rows = await db.execute(
        select(WorkoutAssignment.trainer_id, func.count())
        .join(WorkoutPlanVersion, WorkoutPlanVersion.id == WorkoutAssignment.plan_version_id)
        .where(
            WorkoutAssignment.plan_id == plan_id,
            WorkoutAssignment.status.in_(
                [AssignmentStatus.ACTIVE.value, AssignmentStatus.PAUSED.value]
            ),
            WorkoutAssignment.trainer_id.is_not(None),
            WorkoutPlanVersion.version < version,
        )
        .group_by(WorkoutAssignment.trainer_id)
    )
    notes = []
    for trainer_id, count in rows:
        user_id = await trainer_user_id(db, trainer_id)
        if user_id:
            notes.append(
                Note(
                    NotificationKind.WORKOUT_PLAN_UPDATED,
                    f"plan:{plan_id}:v{version}:trainer:{trainer_id}",
                    f"{name}: version {version} published",
                    f"Version {version} of {name} was published. {count} of your members are on an "
                    "earlier version; reassign them if they should move to the new one.",
                    "workout_plan",
                    plan_id,
                    recipient_user_id=user_id,
                    email=False,
                )
            )
    return notes


# --- Scheduled reminders --------------------------------------------------------------------


async def run_training_reminders(
    db: AsyncSession, *, gym: Gym, now: datetime | None = None
) -> dict[str, int]:
    """Create due reminders for one gym (RLS context = this gym). Idempotent."""
    now = now or utcnow()
    tz = ZoneInfo(gym.timezone)
    local_now = now.astimezone(tz)
    today = local_now.date()
    notes: list[Note] = []
    notes += await _session_reminders(db, gym, now)
    notes += await _outcome_reminders(db, gym, now)
    if WORKOUT_REMINDER_HOURS[0] <= local_now.hour < WORKOUT_REMINDER_HOURS[1]:
        notes += await _workout_reminders(db, gym, today)
    notes += await _missed_workouts(db, gym, today)
    notes += await _membership_expiring(db, gym, today)
    notes += await _payment_confirmations(db, gym, now)
    created = await write(db, gym.id, notes)
    await db.commit()
    return {"candidates": len(notes), "created": created}


async def _session_reminders(db: AsyncSession, gym: Gym, now: datetime) -> list[Note]:
    rows = await db.execute(
        select(TrainingSession, Member, TrainerProfile)
        .join(Member, Member.id == TrainingSession.member_id)
        .join(TrainerProfile, TrainerProfile.id == TrainingSession.trainer_id)
        .where(
            TrainingSession.gym_id == gym.id,
            TrainingSession.status == SessionStatus.SCHEDULED.value,  # never cancelled ones
            TrainingSession.starts_at > now,
            TrainingSession.starts_at <= now + SESSION_REMINDER_WINDOW,
        )
    )
    notes = []
    for session, member, trainer in rows:
        when = local_time(session.starts_at, gym)
        key = f"session:{session.id}:reminder:{session.starts_at.isoformat()}"
        notes.append(
            Note(
                NotificationKind.SESSION_REMINDER,
                key,
                f"Reminder: session {when}",
                f"Your personal-training session with {trainer.full_name} starts {when}.",
                "training_session",
                session.id,
                member=member,
            )
        )
        user_id = await trainer_user_id(db, trainer.id)
        if user_id:
            notes.append(
                Note(
                    NotificationKind.SESSION_REMINDER,
                    key,
                    f"Upcoming: {member.full_name}, {when}",
                    f"Session with {member.full_name} starts {when}.",
                    "training_session",
                    session.id,
                    recipient_user_id=user_id,
                    email=False,
                )
            )
    return notes


async def _outcome_reminders(db: AsyncSession, gym: Gym, now: datetime) -> list[Note]:
    rows = await db.execute(
        select(TrainingSession, Member)
        .join(Member, Member.id == TrainingSession.member_id)
        .where(
            TrainingSession.gym_id == gym.id,
            TrainingSession.status == SessionStatus.SCHEDULED.value,
            TrainingSession.ends_at < now - OUTCOME_REMINDER_AFTER,
            TrainingSession.ends_at > now - timedelta(days=7),
        )
    )
    notes = []
    for session, member in rows:
        user_id = await trainer_user_id(db, session.trainer_id)
        if user_id:
            notes.append(
                Note(
                    NotificationKind.SESSION_UNCONFIRMED,
                    f"session:{session.id}:outcome",
                    f"Record attendance: {member.full_name}",
                    f"The session with {member.full_name} on "
                    f"{local_time(session.starts_at, gym)} has ended. "
                    "Mark it as attended or no-show.",
                    "training_session",
                    session.id,
                    recipient_user_id=user_id,
                    email=False,
                )
            )
    return notes


async def _active_assignments(
    db: AsyncSession, gym: Gym, today: date
) -> list[tuple[WorkoutAssignment, Member, int]]:
    rows = await db.execute(
        select(WorkoutAssignment, Member, WorkoutPlanVersion.days_per_week)
        .join(Member, Member.id == WorkoutAssignment.member_id)
        .join(WorkoutPlanVersion, WorkoutPlanVersion.id == WorkoutAssignment.plan_version_id)
        .where(
            WorkoutAssignment.gym_id == gym.id,
            WorkoutAssignment.status == AssignmentStatus.ACTIVE.value,
            WorkoutAssignment.start_date <= today,
            WorkoutAssignment.end_date >= today,
        )
    )
    return [(a, m, int(d)) for a, m, d in rows]


async def _completed_between(db: AsyncSession, member_id: uuid.UUID, start: date, end: date) -> int:
    return int(
        await db.scalar(
            select(func.count()).where(
                WorkoutLog.member_id == member_id,
                WorkoutLog.status == WorkoutLogStatus.COMPLETED.value,
                WorkoutLog.workout_date >= start,
                WorkoutLog.workout_date <= end,
            )
        )
        or 0
    )


async def _workout_reminders(db: AsyncSession, gym: Gym, today: date) -> list[Note]:
    """Once a day: members behind their weekly target who have not trained in two days."""
    week_start = today - timedelta(days=today.weekday())
    notes = []
    for assignment, member, target in await _active_assignments(db, gym, today):
        done = await _completed_between(db, member.id, week_start, today)
        recent = await db.scalar(
            select(func.count()).where(
                WorkoutLog.member_id == member.id,
                WorkoutLog.status != WorkoutLogStatus.ABANDONED.value,
                WorkoutLog.workout_date >= today - timedelta(days=1),
            )
        )
        if done < target and not recent:
            notes.append(
                Note(
                    NotificationKind.WORKOUT_REMINDER,
                    f"workout_reminder:{member.id}:{today}",
                    "Time for a workout",
                    f"You have done {done} of {target} workouts this week. "
                    "Open your plan to start the next one.",
                    "workout_assignment",
                    assignment.id,
                    member=member,
                    email=False,
                )
            )
    return notes


async def _missed_workouts(db: AsyncSession, gym: Gym, today: date) -> list[Note]:
    """Weekly summary for the previous week (sent from the gym's Monday onwards)."""
    prev_start = today - timedelta(days=today.weekday() + 7)
    prev_end = prev_start + timedelta(days=6)
    notes = []
    for assignment, member, target in await _active_assignments(db, gym, today):
        if assignment.start_date > prev_start:
            continue  # the plan did not cover the whole previous week
        done = await _completed_between(db, member.id, prev_start, prev_end)
        if done < target:
            notes.append(
                Note(
                    NotificationKind.WORKOUT_MISSED,
                    f"workout_missed:{member.id}:{prev_start}",
                    "Last week's workouts",
                    f"You completed {done} of {target} planned workouts last week "
                    f"({prev_start:%d %b} - {prev_end:%d %b}). Keep going this week!",
                    "workout_assignment",
                    assignment.id,
                    member=member,
                    email=False,
                )
            )
    return notes


async def _membership_expiring(db: AsyncSession, gym: Gym, today: date) -> list[Note]:
    """Member-app notice (the staff/email reminders of Milestone 3 are unchanged)."""
    renewal = aliased(MemberSubscription)
    later = (
        select(renewal.id)
        .where(
            renewal.member_id == MemberSubscription.member_id,
            renewal.cancelled_at.is_(None),
            renewal.start_date > today,
        )
        .exists()
    )
    rows = await db.execute(
        select(MemberSubscription, Member)
        .join(Member, Member.id == MemberSubscription.member_id)
        .where(
            MemberSubscription.gym_id == gym.id,
            MemberSubscription.cancelled_at.is_(None),
            MemberSubscription.start_date <= today,
            MemberSubscription.end_date >= today,
            MemberSubscription.end_date <= today + timedelta(days=MEMBERSHIP_NOTICE_DAYS),
            ~later,
        )
    )
    return [
        Note(
            NotificationKind.MEMBERSHIP_EXPIRING,
            f"membership_expiring_app:{sub.id}",
            f"Your membership ends on {sub.end_date:%d %b %Y}",
            f"Your {sub.plan_name} membership ends on {sub.end_date:%d %b %Y}. "
            "Renew at the front desk to keep training.",
            "subscription",
            sub.id,
            member=member,
            email=False,
        )
        for sub, member in rows
    ]


async def _payment_confirmations(db: AsyncSession, gym: Gym, now: datetime) -> list[Note]:
    rows = await db.execute(
        select(Payment, Member)
        .join(Member, Member.id == Payment.member_id)
        .where(
            Payment.gym_id == gym.id,
            Payment.status == PaymentRecordStatus.COMPLETED.value,
            Payment.paid_at.is_not(None),
            Payment.paid_at > now - PAYMENT_LOOKBACK,
        )
    )
    return [
        Note(
            NotificationKind.PAYMENT_RECEIVED,
            f"payment_received:{payment.id}",
            "Payment received",
            f"We received your payment of {payment.currency} {format_amount(payment.amount)}"
            + (f" (receipt {payment.receipt_number})" if payment.receipt_number else "")
            + ". Thank you!",
            "payment",
            payment.id,
            member=member,
            email=False,
        )
        for payment, member in rows
    ]
