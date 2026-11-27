"""Members, membership plans and member subscriptions (+ RLS).

Revision ID: 0002_members_plans_subs
Revises: 0001_identity_tenancy
Create Date: 2026-11-27

* gyms.member_seq: per-gym counter used to generate member codes atomically.
* members / member_photos / membership_plans / member_subscriptions: tenant tables, each
  with a `gym_id` and an RLS policy restricting every command to the current gym.
* ex_member_subscriptions_no_overlap: an EXCLUDE constraint (btree_gist) guaranteeing a
  member never has two non-cancelled subscriptions covering the same day.
* Money columns are NUMERIC(12, 2).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_members_plans_subs"
down_revision: str | None = "0001_identity_tenancy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(12, 2)
TENANT_TABLES = ("members", "member_photos", "membership_plans", "member_subscriptions")


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.add_column(
        "gyms", sa.Column("member_seq", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )

    op.create_table(
        "members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("gym_id", sa.Uuid(), nullable=False),
        sa.Column("member_code", sa.String(length=20), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column("gender", sa.String(length=20), nullable=True),
        sa.Column("address", sa.String(length=300), nullable=True),
        sa.Column("emergency_contact_name", sa.String(length=120), nullable=True),
        sa.Column("emergency_contact_phone", sa.String(length=32), nullable=True),
        sa.Column("joined_on", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("status_reason", sa.String(length=300), nullable=True),
        sa.Column("status_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("has_photo", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("email IS NULL OR email = lower(email)", name=op.f("ck_members_email_lowercase")),
        sa.CheckConstraint("email IS NOT NULL OR phone IS NOT NULL", name=op.f("ck_members_has_contact")),
        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'suspended')", name=op.f("ck_members_status_valid")
        ),
        sa.CheckConstraint(
            "gender IS NULL OR gender IN ('female', 'male', 'non_binary', 'other', 'prefer_not_to_say')",
            name=op.f("ck_members_gender_valid"),
        ),
        sa.CheckConstraint("char_length(btrim(full_name)) > 0", name=op.f("ck_members_full_name_not_blank")),
        sa.CheckConstraint(
            "char_length(btrim(member_code)) > 0", name=op.f("ck_members_member_code_not_blank")
        ),
        sa.ForeignKeyConstraint(["gym_id"], ["gyms.id"], name=op.f("fk_members_gym_id_gyms"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name=op.f("fk_members_created_by_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_members")),
        sa.UniqueConstraint("gym_id", "member_code", name=op.f("uq_members_gym_id_member_code")),
    )
    op.create_index(
        "uq_members_gym_id_email", "members", ["gym_id", "email"], unique=True,
        postgresql_where=sa.text("email IS NOT NULL"),
    )
    op.create_index("ix_members_gym_id_status", "members", ["gym_id", "status"])
    op.create_index("ix_members_gym_id_joined_on", "members", ["gym_id", "joined_on"])
    op.create_index("ix_members_gym_id_full_name", "members", ["gym_id", "full_name"])

    op.create_table(
        "member_photos",
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("gym_id", sa.Uuid(), nullable=False),
        sa.Column("content_type", sa.String(length=30), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png', 'image/webp')",
            name=op.f("ck_member_photos_content_type_valid"),
        ),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_member_photos_size_positive")),
        sa.ForeignKeyConstraint(
            ["member_id"], ["members.id"], name=op.f("fk_member_photos_member_id_members"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["gym_id"], ["gyms.id"], name=op.f("fk_member_photos_gym_id_gyms"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("member_id", name=op.f("pk_member_photos")),
    )
    op.create_index(op.f("ix_member_photos_gym_id"), "member_photos", ["gym_id"])

    op.create_table(
        "membership_plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("gym_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("price", MONEY, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("duration_value", sa.Integer(), nullable=False),
        sa.Column("duration_unit", sa.String(length=10), nullable=False),
        sa.Column("grace_period_days", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_visits", sa.Integer(), nullable=True),
        sa.Column("access_restrictions", sa.String(length=500), nullable=True),
        sa.Column(
            "benefits", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name=op.f("ck_membership_plans_name_not_blank")),
        sa.CheckConstraint("price >= 0", name=op.f("ck_membership_plans_price_non_negative")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_membership_plans_currency_iso4217")),
        sa.CheckConstraint("duration_value > 0", name=op.f("ck_membership_plans_duration_positive")),
        sa.CheckConstraint(
            "duration_unit IN ('days', 'weeks', 'months', 'years')",
            name=op.f("ck_membership_plans_duration_unit_valid"),
        ),
        sa.CheckConstraint(
            "grace_period_days BETWEEN 0 AND 90", name=op.f("ck_membership_plans_grace_period_range")
        ),
        sa.CheckConstraint(
            "max_visits IS NULL OR max_visits > 0", name=op.f("ck_membership_plans_max_visits_positive")
        ),
        sa.ForeignKeyConstraint(
            ["gym_id"], ["gyms.id"], name=op.f("fk_membership_plans_gym_id_gyms"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"],
            name=op.f("fk_membership_plans_created_by_user_id_users"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_membership_plans")),
        sa.UniqueConstraint("gym_id", "name", name=op.f("uq_membership_plans_gym_id_name")),
    )
    op.create_index("ix_membership_plans_gym_id_is_active", "membership_plans", ["gym_id", "is_active"])

    op.create_table(
        "member_subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("gym_id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("plan_id", sa.Uuid(), nullable=False),
        sa.Column("plan_name", sa.String(length=100), nullable=False),
        sa.Column("duration_value", sa.Integer(), nullable=False),
        sa.Column("duration_unit", sa.String(length=10), nullable=False),
        sa.Column("grace_period_days", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("price", MONEY, nullable=False),
        sa.Column("discount_amount", MONEY, server_default=sa.text("0"), nullable=False),
        sa.Column("final_amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("payment_status", sa.String(length=20), server_default="unpaid", nullable=False),
        sa.Column("renewed_from_id", sa.Uuid(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("cancellation_reason", sa.String(length=500), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("end_date >= start_date", name=op.f("ck_member_subscriptions_dates_ordered")),
        sa.CheckConstraint("price >= 0", name=op.f("ck_member_subscriptions_price_non_negative")),
        sa.CheckConstraint(
            "discount_amount >= 0 AND discount_amount <= price",
            name=op.f("ck_member_subscriptions_discount_within_price"),
        ),
        sa.CheckConstraint(
            "final_amount = price - discount_amount",
            name=op.f("ck_member_subscriptions_final_amount_consistent"),
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_member_subscriptions_currency_iso4217")),
        sa.CheckConstraint(
            "duration_unit IN ('days', 'weeks', 'months', 'years')",
            name=op.f("ck_member_subscriptions_duration_unit_valid"),
        ),
        sa.CheckConstraint(
            "payment_status IN ('unpaid', 'partially_paid', 'paid', 'waived')",
            name=op.f("ck_member_subscriptions_payment_status_valid"),
        ),
        sa.CheckConstraint(
            "grace_period_days BETWEEN 0 AND 90", name=op.f("ck_member_subscriptions_grace_period_range")
        ),
        sa.ForeignKeyConstraint(
            ["gym_id"], ["gyms.id"], name=op.f("fk_member_subscriptions_gym_id_gyms"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["member_id"], ["members.id"], name=op.f("fk_member_subscriptions_member_id_members"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"], ["membership_plans.id"],
            name=op.f("fk_member_subscriptions_plan_id_membership_plans"), ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["renewed_from_id"], ["member_subscriptions.id"],
            name=op.f("fk_member_subscriptions_renewed_from_id_member_subscriptions"), ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["cancelled_by_user_id"], ["users.id"],
            name=op.f("fk_member_subscriptions_cancelled_by_user_id_users"), ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"],
            name=op.f("fk_member_subscriptions_created_by_user_id_users"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_member_subscriptions")),
    )
    op.create_index(
        "ix_member_subscriptions_gym_id_member_id_start_date", "member_subscriptions",
        ["gym_id", "member_id", "start_date"],
    )
    op.create_index("ix_member_subscriptions_gym_id_end_date", "member_subscriptions", ["gym_id", "end_date"])
    op.create_index(op.f("ix_member_subscriptions_plan_id"), "member_subscriptions", ["plan_id"])

    # No two non-cancelled subscriptions of one member may cover the same day.
    # btree_gist is a trusted extension (PostgreSQL 13+), creatable by the database owner.
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.execute(
        "ALTER TABLE member_subscriptions ADD CONSTRAINT ex_member_subscriptions_no_overlap "
        "EXCLUDE USING gist (member_id WITH =, daterange(start_date, end_date, '[]') WITH &&) "
        "WHERE (cancelled_at IS NULL)"
    )

    # Row-level security: every command is limited to the current gym.
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_tenant ON {table} FOR ALL "
            "USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id())"
        )


def downgrade() -> None:
    # The btree_gist extension is left installed: other objects may use it.
    for table in ("member_subscriptions", "membership_plans", "member_photos", "members"):
        op.drop_table(table)
    op.drop_column("gyms", "member_seq")
