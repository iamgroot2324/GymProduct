"""Attendance (QR check-in), attendance history, scan log and member-app access (+ RLS).

* attendance_records: one row per visit. A partial unique index allows only one open visit
  (status 'checked_in') per member per gym. No DELETE policy: history is voided, never
  deleted. attendance_events (change history) and attendance_scan_attempts are append-only
  (select + insert policies only).
* attendance_qr_credentials: SHA-256 digests of short-lived single-use QR tokens. Unused
  expired credentials may be deleted (cleanup); consumed ones are referenced by attendance.
* gym_memberships.member_id links a "member" role login to its member record;
  staff_invitations gains role 'member' (+ member_id) for member-app invitations.
* member_subscriptions.max_visits: visit allowance copied from the plan at sale time
  (backfilled from the current plan for existing subscriptions).
* notifications.kind gains check_in_denied and member_inactive.

Downgrade removes member-app invitations/logins and attendance notifications, because the
restored constraints cannot represent them.

Revision ID: 0004_attendance
Revises: 0003_payments_finance
Create Date: 2026-11-27 16:22:29.713712+00:00

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0004_attendance'
down_revision: str | None = '0003_payments_finance'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE_SQL = [
    # Existing subscriptions keep the visit limit of their plan as it is today.
    "UPDATE member_subscriptions s SET max_visits = p.max_visits FROM membership_plans p WHERE p.id = s.plan_id AND p.max_visits IS NOT NULL",
    "ALTER TABLE member_subscriptions ADD CONSTRAINT ck_member_subscriptions_max_visits_positive CHECK (max_visits IS NULL OR max_visits > 0)",
    "ALTER TABLE gym_memberships ADD CONSTRAINT ck_gym_memberships_member_link_consistent CHECK ((role = 'member') = (member_id IS NOT NULL))",
    "ALTER TABLE staff_invitations DROP CONSTRAINT ck_staff_invitations_role_valid",
    "ALTER TABLE staff_invitations ADD CONSTRAINT ck_staff_invitations_role_valid CHECK (role IN ('manager', 'receptionist', 'trainer', 'member'))",
    "ALTER TABLE staff_invitations ADD CONSTRAINT ck_staff_invitations_member_link_consistent CHECK ((role = 'member') = (member_id IS NOT NULL))",
    "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_valid",
    "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_valid CHECK (kind IN ('membership_expiring', 'membership_expired', 'invoice_due_soon', 'invoice_overdue', 'payment_failed', 'check_in_denied', 'member_inactive'))",
    # --- RLS ---
    "ALTER TABLE attendance_records ENABLE ROW LEVEL SECURITY",
    "CREATE POLICY attendance_records_select ON attendance_records FOR SELECT USING (gym_id = app_current_gym_id())",
    "CREATE POLICY attendance_records_insert ON attendance_records FOR INSERT WITH CHECK (gym_id = app_current_gym_id())",
    "CREATE POLICY attendance_records_update ON attendance_records FOR UPDATE USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id())",
    "ALTER TABLE attendance_events ENABLE ROW LEVEL SECURITY",
    "CREATE POLICY attendance_events_select ON attendance_events FOR SELECT USING (gym_id = app_current_gym_id())",
    "CREATE POLICY attendance_events_insert ON attendance_events FOR INSERT WITH CHECK (gym_id = app_current_gym_id())",
    "ALTER TABLE attendance_scan_attempts ENABLE ROW LEVEL SECURITY",
    "CREATE POLICY attendance_scan_attempts_select ON attendance_scan_attempts FOR SELECT USING (gym_id = app_current_gym_id())",
    "CREATE POLICY attendance_scan_attempts_insert ON attendance_scan_attempts FOR INSERT WITH CHECK (gym_id = app_current_gym_id())",
    "ALTER TABLE attendance_qr_credentials ENABLE ROW LEVEL SECURITY",
    "CREATE POLICY attendance_qr_credentials_select ON attendance_qr_credentials FOR SELECT USING (gym_id = app_current_gym_id())",
    "CREATE POLICY attendance_qr_credentials_insert ON attendance_qr_credentials FOR INSERT WITH CHECK (gym_id = app_current_gym_id())",
    "CREATE POLICY attendance_qr_credentials_update ON attendance_qr_credentials FOR UPDATE USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id())",
    # Only never-used credentials can be deleted (cleanup); used ones back attendance rows.
    "CREATE POLICY attendance_qr_credentials_delete ON attendance_qr_credentials FOR DELETE USING (gym_id = app_current_gym_id() AND consumed_at IS NULL)",
]

DOWNGRADE_SQL = [
    "DELETE FROM notifications WHERE kind IN ('check_in_denied', 'member_inactive')",
    "ALTER TABLE notifications DROP CONSTRAINT ck_notifications_kind_valid",
    "ALTER TABLE notifications ADD CONSTRAINT ck_notifications_kind_valid CHECK (kind IN ('membership_expiring', 'membership_expired', 'invoice_due_soon', 'invoice_overdue', 'payment_failed'))",
    "DELETE FROM staff_invitations WHERE role = 'member'",
    "ALTER TABLE staff_invitations DROP CONSTRAINT ck_staff_invitations_member_link_consistent",
    "ALTER TABLE staff_invitations DROP CONSTRAINT ck_staff_invitations_role_valid",
    "ALTER TABLE staff_invitations ADD CONSTRAINT ck_staff_invitations_role_valid CHECK (role IN ('manager', 'receptionist', 'trainer'))",
    "DELETE FROM gym_memberships WHERE role = 'member'",
    "ALTER TABLE gym_memberships DROP CONSTRAINT ck_gym_memberships_member_link_consistent",
    "ALTER TABLE member_subscriptions DROP CONSTRAINT ck_member_subscriptions_max_visits_positive",
]


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table('attendance_qr_credentials',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('member_id', sa.Uuid(), nullable=False),
    sa.Column('issued_to_user_id', sa.Uuid(), nullable=True),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('consumed_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('expires_at > created_at', name=op.f('ck_attendance_qr_credentials_expires_after_creation')),
    sa.ForeignKeyConstraint(['consumed_by_user_id'], ['users.id'], name=op.f('fk_attendance_qr_credentials_consumed_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_attendance_qr_credentials_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['issued_to_user_id'], ['users.id'], name=op.f('fk_attendance_qr_credentials_issued_to_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['member_id'], ['members.id'], name=op.f('fk_attendance_qr_credentials_member_id_members'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_attendance_qr_credentials')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_attendance_qr_credentials_token_hash'))
    )
    op.create_index('ix_attendance_qr_credentials_expires_at', 'attendance_qr_credentials', ['expires_at'], unique=False)
    op.create_index('ix_attendance_qr_credentials_gym_id_member_id_created_at', 'attendance_qr_credentials', ['gym_id', 'member_id', 'created_at'], unique=False)
    op.create_table('attendance_records',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('member_id', sa.Uuid(), nullable=False),
    sa.Column('subscription_id', sa.Uuid(), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('method', sa.String(length=10), nullable=False),
    sa.Column('check_in_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('check_out_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('check_out_method', sa.String(length=10), nullable=True),
    sa.Column('duration_seconds', sa.Integer(), nullable=True),
    sa.Column('qr_credential_id', sa.Uuid(), nullable=True),
    sa.Column('note', sa.String(length=300), nullable=True),
    sa.Column('checked_in_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('checked_out_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('correction_reason', sa.String(length=300), nullable=True),
    sa.Column('corrected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('corrected_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('void_reason', sa.String(length=300), nullable=True),
    sa.Column('voided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('voided_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("check_out_method IS NULL OR check_out_method IN ('manual', 'auto')", name=op.f('ck_attendance_records_check_out_method_valid')),
    sa.CheckConstraint("method <> 'manual' OR note IS NOT NULL", name=op.f('ck_attendance_records_manual_has_reason')),
    sa.CheckConstraint("method <> 'qr' OR qr_credential_id IS NOT NULL", name=op.f('ck_attendance_records_qr_has_credential')),
    sa.CheckConstraint("method IN ('qr', 'manual')", name=op.f('ck_attendance_records_method_valid')),
    sa.CheckConstraint("status <> 'checked_in' OR check_out_at IS NULL", name=op.f('ck_attendance_records_open_visit_has_no_check_out')),
    sa.CheckConstraint("status <> 'checked_out' OR (check_out_at IS NOT NULL AND duration_seconds IS NOT NULL)", name=op.f('ck_attendance_records_checked_out_has_time')),
    sa.CheckConstraint("status <> 'voided' OR (void_reason IS NOT NULL AND voided_at IS NOT NULL)", name=op.f('ck_attendance_records_void_has_reason')),
    sa.CheckConstraint("status IN ('checked_in', 'checked_out', 'auto_closed', 'voided')", name=op.f('ck_attendance_records_status_valid')),
    sa.CheckConstraint('check_out_at IS NULL OR check_out_at >= check_in_at', name=op.f('ck_attendance_records_check_out_after_in')),
    sa.CheckConstraint('duration_seconds IS NULL OR duration_seconds >= 0', name=op.f('ck_attendance_records_duration_non_negative')),
    sa.ForeignKeyConstraint(['checked_in_by_user_id'], ['users.id'], name=op.f('fk_attendance_records_checked_in_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['checked_out_by_user_id'], ['users.id'], name=op.f('fk_attendance_records_checked_out_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['corrected_by_user_id'], ['users.id'], name=op.f('fk_attendance_records_corrected_by_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_attendance_records_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['member_id'], ['members.id'], name=op.f('fk_attendance_records_member_id_members'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['qr_credential_id'], ['attendance_qr_credentials.id'], name=op.f('fk_attendance_records_qr_credential_id_attendance_qr_credentials'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['subscription_id'], ['member_subscriptions.id'], name=op.f('fk_attendance_records_subscription_id_member_subscriptions'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['voided_by_user_id'], ['users.id'], name=op.f('fk_attendance_records_voided_by_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_attendance_records'))
    )
    op.create_index('ix_attendance_records_gym_id_check_in_at', 'attendance_records', ['gym_id', 'check_in_at'], unique=False)
    op.create_index('ix_attendance_records_gym_id_member_id_check_in_at', 'attendance_records', ['gym_id', 'member_id', 'check_in_at'], unique=False)
    op.create_index('ix_attendance_records_subscription_id', 'attendance_records', ['subscription_id'], unique=False)
    op.create_index('uq_attendance_records_open_visit', 'attendance_records', ['gym_id', 'member_id'], unique=True, postgresql_where=sa.text("status = 'checked_in'"))
    op.create_index('uq_attendance_records_qr_credential_id', 'attendance_records', ['qr_credential_id'], unique=True, postgresql_where=sa.text('qr_credential_id IS NOT NULL'))
    op.create_table('attendance_events',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('record_id', sa.Uuid(), nullable=False),
    sa.Column('action', sa.String(length=20), nullable=False),
    sa.Column('actor_user_id', sa.Uuid(), nullable=True),
    sa.Column('reason', sa.String(length=300), nullable=True),
    sa.Column('previous', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('changes', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("action IN ('check_in', 'check_out', 'auto_close', 'correct', 'void')", name=op.f('ck_attendance_events_action_valid')),
    sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_attendance_events_actor_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_attendance_events_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['record_id'], ['attendance_records.id'], name=op.f('fk_attendance_events_record_id_attendance_records'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_attendance_events'))
    )
    op.create_index('ix_attendance_events_gym_id_occurred_at', 'attendance_events', ['gym_id', 'occurred_at'], unique=False)
    op.create_index('ix_attendance_events_record_id', 'attendance_events', ['record_id'], unique=False)
    op.create_table('attendance_scan_attempts',
    sa.Column('gym_id', sa.Uuid(), nullable=False),
    sa.Column('scanned_by_user_id', sa.Uuid(), nullable=True),
    sa.Column('outcome', sa.String(length=30), nullable=False),
    sa.Column('member_id', sa.Uuid(), nullable=True),
    sa.Column('record_id', sa.Uuid(), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("outcome IN ('checked_in', 'invalid_qr', 'qr_expired', 'qr_already_used', 'member_not_active', 'membership_not_valid', 'visit_limit_reached', 'already_checked_in')", name=op.f('ck_attendance_scan_attempts_outcome_valid')),
    sa.ForeignKeyConstraint(['gym_id'], ['gyms.id'], name=op.f('fk_attendance_scan_attempts_gym_id_gyms'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['member_id'], ['members.id'], name=op.f('fk_attendance_scan_attempts_member_id_members'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['record_id'], ['attendance_records.id'], name=op.f('fk_attendance_scan_attempts_record_id_attendance_records'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['scanned_by_user_id'], ['users.id'], name=op.f('fk_attendance_scan_attempts_scanned_by_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_attendance_scan_attempts'))
    )
    op.create_index('ix_attendance_scan_attempts_gym_id_occurred_at', 'attendance_scan_attempts', ['gym_id', 'occurred_at'], unique=False)
    op.add_column('gym_memberships', sa.Column('member_id', sa.Uuid(), nullable=True))
    op.create_index('uq_gym_memberships_gym_id_member_id', 'gym_memberships', ['gym_id', 'member_id'], unique=True, postgresql_where=sa.text('member_id IS NOT NULL'))
    op.create_foreign_key(op.f('fk_gym_memberships_member_id_members'), 'gym_memberships', 'members', ['member_id'], ['id'], ondelete='CASCADE')
    op.add_column('member_subscriptions', sa.Column('max_visits', sa.Integer(), nullable=True))
    op.add_column('staff_invitations', sa.Column('member_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f('fk_staff_invitations_member_id_members'), 'staff_invitations', 'members', ['member_id'], ['id'], ondelete='CASCADE')
    # ### end Alembic commands ###
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_constraint(op.f('fk_staff_invitations_member_id_members'), 'staff_invitations', type_='foreignkey')
    op.drop_column('staff_invitations', 'member_id')
    op.drop_column('member_subscriptions', 'max_visits')
    op.drop_constraint(op.f('fk_gym_memberships_member_id_members'), 'gym_memberships', type_='foreignkey')
    op.drop_index('uq_gym_memberships_gym_id_member_id', table_name='gym_memberships', postgresql_where=sa.text('member_id IS NOT NULL'))
    op.drop_column('gym_memberships', 'member_id')
    op.drop_index('ix_attendance_scan_attempts_gym_id_occurred_at', table_name='attendance_scan_attempts')
    op.drop_table('attendance_scan_attempts')
    op.drop_index('ix_attendance_events_record_id', table_name='attendance_events')
    op.drop_index('ix_attendance_events_gym_id_occurred_at', table_name='attendance_events')
    op.drop_table('attendance_events')
    op.drop_index('uq_attendance_records_qr_credential_id', table_name='attendance_records', postgresql_where=sa.text('qr_credential_id IS NOT NULL'))
    op.drop_index('uq_attendance_records_open_visit', table_name='attendance_records', postgresql_where=sa.text("status = 'checked_in'"))
    op.drop_index('ix_attendance_records_subscription_id', table_name='attendance_records')
    op.drop_index('ix_attendance_records_gym_id_member_id_check_in_at', table_name='attendance_records')
    op.drop_index('ix_attendance_records_gym_id_check_in_at', table_name='attendance_records')
    op.drop_table('attendance_records')
    op.drop_index('ix_attendance_qr_credentials_gym_id_member_id_created_at', table_name='attendance_qr_credentials')
    op.drop_index('ix_attendance_qr_credentials_expires_at', table_name='attendance_qr_credentials')
    op.drop_table('attendance_qr_credentials')
    # ### end Alembic commands ###
