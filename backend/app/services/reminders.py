"""Automated reminders and notification history.

* Every reminder has a dedupe key (e.g. "membership_expiring:<subscription id>"); the unique
  (gym, channel, dedupe_key) constraint plus INSERT ... ON CONFLICT DO NOTHING guarantees it
  is created at most once however often the scheduler runs.
* Each reminder is recorded as an in-app notification for the gym's staff. An email to the
  member is added only if the gym enabled email reminders AND the member's consent is recorded
  AND they have an email address.
* Email failures are kept with the error and retried on later runs up to MAX_ATTEMPTS.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from anyio import to_thread
from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.money import format_amount
from app.db.base import utcnow
from app.models import (
    Gym,
    Invoice,
    InvoiceStatus,
    Member,
    MemberNotificationPreference,
    MemberStatus,
    MemberSubscription,
    Notification,
    NotificationChannel,
    NotificationKind,
    NotificationStatus,
    Payment,
    PaymentMethod,
    PaymentRecordStatus,
)
from app.services import billing
from app.services.email import EmailSender, OutgoingEmail
from app.services.members import gym_today

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
EXPIRED_LOOKBACK_DAYS = 7
FAILED_PAYMENT_LOOKBACK = timedelta(days=3)


@dataclass(frozen=True, slots=True)
class Reminder:
    kind: NotificationKind
    dedupe_key: str
    member: Member
    subject: str
    body: str
    related_type: str
    related_id: uuid.UUID
    email: bool = True  # False: staff-only (in-app) notification


def _later_live_subscription(sub: Any) -> Any:
    other = aliased(MemberSubscription)
    return exists().where(
        other.member_id == sub.member_id,
        other.cancelled_at.is_(None),
        other.start_date > sub.end_date,
    )


async def _collect(
    db: AsyncSession, gym: Gym, today: date, expiry_days: int, due_days: int
) -> list[Reminder]:
    reminders: list[Reminder] = []
    S = MemberSubscription
    active_member = Member.status == MemberStatus.ACTIVE.value

    expiring = await db.execute(
        select(S, Member)
        .join(Member, Member.id == S.member_id)
        .where(
            S.gym_id == gym.id,
            S.cancelled_at.is_(None),
            S.start_date <= today,
            S.end_date >= today,
            S.end_date <= today + timedelta(days=expiry_days),
            active_member,
            ~_later_live_subscription(S),
        )
    )
    for sub, member in expiring.all():
        reminders.append(
            Reminder(
                NotificationKind.MEMBERSHIP_EXPIRING,
                f"membership_expiring:{sub.id}",
                member,
                f"Your {sub.plan_name} membership at {gym.name} ends on {sub.end_date:%d %b %Y}",
                f"Hi {member.full_name},\n\nYour {sub.plan_name} membership at {gym.name} ends on "
                f"{sub.end_date:%d %b %Y}. Renew at the front desk to keep training "
                "without a break.\n",
                "member_subscription",
                sub.id,
            )
        )

    expired = await db.execute(
        select(S, Member)
        .join(Member, Member.id == S.member_id)
        .where(
            S.gym_id == gym.id,
            S.cancelled_at.is_(None),
            S.end_date + S.grace_period_days < today,
            S.end_date + S.grace_period_days >= today - timedelta(days=EXPIRED_LOOKBACK_DAYS),
            active_member,
            ~_later_live_subscription(S),
        )
    )
    for sub, member in expired.all():
        reminders.append(
            Reminder(
                NotificationKind.MEMBERSHIP_EXPIRED,
                f"membership_expired:{sub.id}",
                member,
                f"Your {gym.name} membership has expired",
                f"Hi {member.full_name},\n\nYour {sub.plan_name} membership ended on "
                f"{sub.end_date:%d %b %Y}. "
                "Renew it at the front desk whenever you are ready to come back.\n",
                "member_subscription",
                sub.id,
            )
        )

    open_invoice = Invoice.status.in_(
        [InvoiceStatus.ISSUED.value, InvoiceStatus.PARTIALLY_PAID.value]
    )
    due_soon = await db.execute(
        select(Invoice, Member)
        .join(Member, Member.id == Invoice.member_id)
        .where(
            Invoice.gym_id == gym.id,
            open_invoice,
            Invoice.total > Invoice.amount_paid,
            Invoice.due_date >= today,
            Invoice.due_date <= today + timedelta(days=due_days),
        )
    )
    for inv, member in due_soon.all():
        reminders.append(
            Reminder(
                NotificationKind.INVOICE_DUE_SOON,
                f"invoice_due:{inv.id}",
                member,
                f"Payment due {inv.due_date:%d %b %Y} for invoice {inv.invoice_number}",
                f"Hi {member.full_name},\n\n{inv.currency} "
                f"{format_amount(inv.balance_due)} is due on "
                f"{inv.due_date:%d %b %Y} for invoice {inv.invoice_number} at {gym.name}.\n",
                "invoice",
                inv.id,
            )
        )

    overdue = await db.execute(
        select(Invoice, Member)
        .join(Member, Member.id == Invoice.member_id)
        .where(
            Invoice.gym_id == gym.id,
            open_invoice,
            Invoice.total > Invoice.amount_paid,
            Invoice.due_date < today,
        )
    )
    year, week, _ = today.isocalendar()
    for inv, member in overdue.all():
        reminders.append(
            Reminder(
                NotificationKind.INVOICE_OVERDUE,
                f"invoice_overdue:{inv.id}:{year}-W{week:02d}",  # at most weekly
                member,
                f"Outstanding balance on invoice {inv.invoice_number}",
                f"Hi {member.full_name},\n\nInvoice {inv.invoice_number} at {gym.name} was due on "
                f"{inv.due_date:%d %b %Y}; {inv.currency} {format_amount(inv.balance_due)} "
                "is still outstanding.\n",
                "invoice",
                inv.id,
            )
        )

    failed = await db.execute(
        select(Payment, Member)
        .join(Member, Member.id == Payment.member_id)
        .where(
            Payment.gym_id == gym.id,
            Payment.status == PaymentRecordStatus.FAILED.value,
            Payment.method.in_([PaymentMethod.ESEWA.value, PaymentMethod.KHALTI.value]),
            Payment.updated_at >= utcnow() - FAILED_PAYMENT_LOOKBACK,
        )
    )
    for payment, member in failed.all():
        reminders.append(
            Reminder(
                NotificationKind.PAYMENT_FAILED,
                f"payment_failed:{payment.id}",
                member,
                f"Your online payment to {gym.name} did not go through",
                f"Hi {member.full_name},\n\nYour {payment.method} payment of {payment.currency} "
                f"{format_amount(payment.amount)} was not completed, so no money was taken for it. "
                "Please try again or pay at the front desk.\n",
                "payment",
                payment.id,
            )
        )
    # Attendance: members with a current membership who have not visited recently
    # (staff in-app only, at most once a week per member).
    from app.services.attendance_analytics import inactive_members

    for row in await inactive_members(db, gym=gym):
        idle = await db.get(Member, row["member_id"])
        if idle is None:  # pragma: no cover - selected a moment ago
            continue
        last = row["last_visit_at"]
        reminders.append(
            Reminder(
                NotificationKind.MEMBER_INACTIVE,
                f"member_inactive:{idle.id}:{year}-W{week:02d}",
                idle,
                f"{idle.full_name} has not visited recently",
                f"{idle.full_name} ({idle.member_code}) has a current membership but "
                + (
                    f"last visited on {last.astimezone(ZoneInfo(gym.timezone)):%d %b %Y}."
                    if last
                    else "has not visited yet."
                )
                + " Consider reaching out.\n",
                "member",
                idle.id,
                email=False,
            )
        )
    return reminders


async def _insert(db: AsyncSession, values: dict[str, Any]) -> bool:
    stmt = (
        insert(Notification)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["gym_id", "channel", "dedupe_key"])
        .returning(Notification.id)
    )
    return (await db.execute(stmt)).scalar_one_or_none() is not None


async def _deliver_emails(db: AsyncSession, gym: Gym, sender: EmailSender | None) -> dict[str, int]:
    counts = {"emails_sent": 0, "emails_failed": 0}
    rows = list(
        await db.scalars(
            select(Notification)
            .where(
                Notification.gym_id == gym.id,
                Notification.channel == NotificationChannel.EMAIL.value,
                Notification.status.in_(
                    [NotificationStatus.PENDING.value, NotificationStatus.FAILED.value]
                ),
                Notification.attempts < MAX_ATTEMPTS,
            )
            .with_for_update(skip_locked=True)
            .limit(200)
        )
    )
    for note in rows:
        if sender is None or not note.recipient:
            note.status = NotificationStatus.SKIPPED.value
            note.last_error = (
                "Email delivery is not configured." if sender is None else "No recipient."
            )
            continue
        note.attempts += 1
        message = OutgoingEmail(to=note.recipient, subject=note.subject, text_body=note.body)
        try:
            await to_thread.run_sync(sender.send, message)
        except Exception as exc:  # transient SMTP problems are retried on the next run
            note.status = NotificationStatus.FAILED.value
            note.last_error = f"{type(exc).__name__}: {exc}"[:300]
            counts["emails_failed"] += 1
            logger.warning(
                "Reminder email failed (attempt %s): %s", note.attempts, type(exc).__name__
            )
        else:
            note.status = NotificationStatus.SENT.value
            note.sent_at = utcnow()
            note.last_error = None
            counts["emails_sent"] += 1
    return counts


async def run_gym_reminders(
    db: AsyncSession, *, gym: Gym, sender: EmailSender | None, today: date | None = None
) -> dict[str, int]:
    """Create due reminders for one gym (RLS context must already be this gym) and deliver
    pending emails. Safe to run repeatedly."""
    settings = await billing.get_settings(db, gym.id)
    counts = {"created": 0, "emails_queued": 0}
    if not settings.reminders_enabled:
        await db.commit()
        return {**counts, "disabled": 1}
    today = today or gym_today(gym)
    reminders = await _collect(
        db, gym, today, settings.expiry_reminder_days, settings.due_reminder_days
    )
    consent = set()
    if settings.email_reminders_enabled and reminders:
        consent = set(
            await db.scalars(
                select(MemberNotificationPreference.member_id).where(
                    MemberNotificationPreference.gym_id == gym.id,
                    MemberNotificationPreference.email_reminders.is_(True),
                )
            )
        )
    now = utcnow()
    for reminder in reminders:
        base = {
            "gym_id": gym.id,
            "member_id": reminder.member.id,
            "kind": reminder.kind.value,
            "dedupe_key": reminder.dedupe_key,
            "subject": reminder.subject[:200],
            "body": reminder.body,
            "related_type": reminder.related_type,
            "related_id": reminder.related_id,
            "created_at": now,
            "attempts": 0,
        }
        if await _insert(
            db,
            {
                **base,
                "id": uuid.uuid4(),
                "channel": NotificationChannel.IN_APP.value,
                "status": NotificationStatus.SENT.value,
                "sent_at": now,
                "recipient": None,
            },
        ):
            counts["created"] += 1
        if (
            reminder.email
            and reminder.member.id in consent
            and reminder.member.email
            and await _insert(
                db,
                {
                    **base,
                    "id": uuid.uuid4(),
                    "channel": NotificationChannel.EMAIL.value,
                    "status": NotificationStatus.PENDING.value,
                    "recipient": reminder.member.email,
                },
            )
        ):
            counts["emails_queued"] += 1
    delivered = await _deliver_emails(db, gym, sender) if settings.email_reminders_enabled else {}
    await db.commit()
    return {**counts, **delivered}
