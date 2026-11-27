"""Identity, organizations, gyms, staff memberships/invitations, sessions, audit log + RLS.

Revision ID: 0001_identity_tenancy
Revises:
Create Date: 2026-11-27

Row-level security
------------------
Tenant tables get RLS policies keyed on transaction-local settings that the API sets
for every request (see app/db/session.py):

* app.current_user_id        - the authenticated user
* app.current_gym_id         - the gym resolved from that user's membership
* app.invitation_token_hash  - digest of an invitation token presented by the caller

RLS is ENABLED (not FORCED): the schema owner that runs migrations bypasses it, while the
least-privileged runtime role used by the API is always subject to it. Tables without
policies for a command (e.g. UPDATE/DELETE on audit_logs) deny that command entirely.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_identity_tenancy"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _execute_script(sql: str) -> None:
    """asyncpg cannot prepare several commands at once: run statements one by one.
    (Statements in this file contain no semicolons inside bodies or literals.)"""
    for chunk in sql.split(";\n"):
        code = "\n".join(
            line for line in chunk.splitlines() if not line.strip().startswith("--")
        ).strip()
        if code:
            op.execute(code)


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


RLS_FUNCTIONS = """
CREATE FUNCTION app_current_user_id() RETURNS uuid
    LANGUAGE sql STABLE PARALLEL SAFE
    AS $$ SELECT NULLIF(current_setting('app.current_user_id', true), '')::uuid $$;

CREATE FUNCTION app_current_gym_id() RETURNS uuid
    LANGUAGE sql STABLE PARALLEL SAFE
    AS $$ SELECT NULLIF(current_setting('app.current_gym_id', true), '')::uuid $$;

CREATE FUNCTION app_invitation_token_hash() RETURNS text
    LANGUAGE sql STABLE PARALLEL SAFE
    AS $$ SELECT NULLIF(current_setting('app.invitation_token_hash', true), '') $$;
"""

RLS_POLICIES = """
-- organizations: visible to their owner and to members of any of their gyms.
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
CREATE POLICY organizations_select ON organizations FOR SELECT
    USING (owner_user_id = app_current_user_id()
           OR EXISTS (SELECT 1 FROM gyms g WHERE g.organization_id = organizations.id));
CREATE POLICY organizations_insert ON organizations FOR INSERT
    WITH CHECK (owner_user_id = app_current_user_id());
CREATE POLICY organizations_update ON organizations FOR UPDATE
    USING (owner_user_id = app_current_user_id())
    WITH CHECK (owner_user_id = app_current_user_id());

-- gyms: the current tenant, plus gyms the current user belongs to (for "my gyms").
ALTER TABLE gyms ENABLE ROW LEVEL SECURITY;
CREATE POLICY gyms_select ON gyms FOR SELECT
    USING (id = app_current_gym_id()
           OR EXISTS (SELECT 1 FROM gym_memberships m
                      WHERE m.gym_id = gyms.id AND m.user_id = app_current_user_id()));
CREATE POLICY gyms_insert ON gyms FOR INSERT WITH CHECK (id = app_current_gym_id());
CREATE POLICY gyms_update ON gyms FOR UPDATE
    USING (id = app_current_gym_id()) WITH CHECK (id = app_current_gym_id());

-- gym_memberships: the current tenant's rows, plus the current user's own memberships.
ALTER TABLE gym_memberships ENABLE ROW LEVEL SECURITY;
CREATE POLICY gym_memberships_select ON gym_memberships FOR SELECT
    USING (gym_id = app_current_gym_id() OR user_id = app_current_user_id());
CREATE POLICY gym_memberships_insert ON gym_memberships FOR INSERT
    WITH CHECK (gym_id = app_current_gym_id());
CREATE POLICY gym_memberships_update ON gym_memberships FOR UPDATE
    USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id());
CREATE POLICY gym_memberships_delete ON gym_memberships FOR DELETE
    USING (gym_id = app_current_gym_id());

-- staff_invitations: the current tenant's rows, plus the single row whose token the
-- caller presented (used to preview/accept before the tenant is known).
ALTER TABLE staff_invitations ENABLE ROW LEVEL SECURITY;
CREATE POLICY staff_invitations_select ON staff_invitations FOR SELECT
    USING (gym_id = app_current_gym_id() OR token_hash = app_invitation_token_hash());
CREATE POLICY staff_invitations_insert ON staff_invitations FOR INSERT
    WITH CHECK (gym_id = app_current_gym_id());
CREATE POLICY staff_invitations_update ON staff_invitations FOR UPDATE
    USING (gym_id = app_current_gym_id()) WITH CHECK (gym_id = app_current_gym_id());
CREATE POLICY staff_invitations_delete ON staff_invitations FOR DELETE
    USING (gym_id = app_current_gym_id());

-- audit_logs: append-only. Tenant rows readable within the tenant; no UPDATE/DELETE.
ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
CREATE POLICY audit_logs_select ON audit_logs FOR SELECT
    USING (gym_id = app_current_gym_id());
CREATE POLICY audit_logs_insert ON audit_logs FOR INSERT
    WITH CHECK (gym_id IS NULL OR gym_id = app_current_gym_id());
"""


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lowercase")),
        sa.CheckConstraint(
            "char_length(btrim(full_name)) > 0", name=op.f("ck_users_full_name_not_blank")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )

    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "char_length(btrim(name)) > 0", name=op.f("ck_organizations_name_not_blank")
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_organizations_owner_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organizations")),
        sa.UniqueConstraint("owner_user_id", name=op.f("uq_organizations_owner_user_id")),
    )

    op.create_table(
        "gyms",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("timezone", sa.String(length=64), server_default="UTC", nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("address_line1", sa.String(length=200), nullable=True),
        sa.Column("address_line2", sa.String(length=200), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=True),
        sa.Column("state", sa.String(length=100), nullable=True),
        sa.Column("postal_code", sa.String(length=20), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        *_timestamps(),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name=op.f("ck_gyms_name_not_blank")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_gyms_currency_iso4217")),
        sa.CheckConstraint(
            "country_code IS NULL OR country_code ~ '^[A-Z]{2}$'",
            name=op.f("ck_gyms_country_code_iso3166"),
        ),
        sa.CheckConstraint("status IN ('active', 'suspended')", name=op.f("ck_gyms_status_valid")),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_gyms_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gyms")),
    )
    op.create_index(op.f("ix_gyms_organization_id"), "gyms", ["organization_id"])

    op.create_table(
        "gym_memberships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("gym_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("invited_by_user_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "role IN ('owner', 'manager', 'receptionist', 'trainer', 'member')",
            name=op.f("ck_gym_memberships_role_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended')", name=op.f("ck_gym_memberships_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["gym_id"], ["gyms.id"], name=op.f("fk_gym_memberships_gym_id_gyms"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_gym_memberships_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"],
            ["users.id"],
            name=op.f("fk_gym_memberships_invited_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gym_memberships")),
        sa.UniqueConstraint("gym_id", "user_id", name=op.f("uq_gym_memberships_gym_id_user_id")),
    )
    op.create_index(op.f("ix_gym_memberships_user_id"), "gym_memberships", ["user_id"])

    op.create_table(
        "staff_invitations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("gym_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("invited_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_user_id", sa.Uuid(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_staff_invitations_email_lowercase")),
        sa.CheckConstraint(
            "role IN ('manager', 'receptionist', 'trainer')",
            name=op.f("ck_staff_invitations_role_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')",
            name=op.f("ck_staff_invitations_status_valid"),
        ),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_staff_invitations_expires_after_creation")
        ),
        sa.ForeignKeyConstraint(
            ["gym_id"],
            ["gyms.id"],
            name=op.f("fk_staff_invitations_gym_id_gyms"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"],
            ["users.id"],
            name=op.f("fk_staff_invitations_invited_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["accepted_by_user_id"],
            ["users.id"],
            name=op.f("fk_staff_invitations_accepted_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by_user_id"],
            ["users.id"],
            name=op.f("fk_staff_invitations_revoked_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_staff_invitations")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_staff_invitations_token_hash")),
    )
    op.create_index(
        "uq_staff_invitations_gym_id_email_pending",
        "staff_invitations",
        ["gym_id", "email"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_staff_invitations_gym_id_status_created_at",
        "staff_invitations",
        ["gym_id", "status", "created_at"],
    )

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("client_type", sa.String(length=10), nullable=False),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=50), nullable=True),
        sa.CheckConstraint(
            "client_type IN ('web', 'mobile')", name=op.f("ck_auth_sessions_client_type_valid")
        ),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_auth_sessions_expires_after_creation")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_auth_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_sessions")),
    )
    op.create_index(op.f("ix_auth_sessions_user_id"), "auth_sessions", ["user_id"])

    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("replaced_by_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_refresh_tokens_expires_after_creation")
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["auth_sessions.id"],
            name=op.f("fk_refresh_tokens_session_id_auth_sessions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by_id"],
            ["refresh_tokens.id"],
            name=op.f("fk_refresh_tokens_replaced_by_id_refresh_tokens"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refresh_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_refresh_tokens_token_hash")),
    )
    op.create_index(op.f("ix_refresh_tokens_session_id"), "refresh_tokens", ["session_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("gym_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("target_type", sa.String(length=50), nullable=True),
        sa.Column("target_id", sa.String(length=64), nullable=True),
        sa.Column("ip_address", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(length=512), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_audit_logs_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["gym_id"], ["gyms.id"], name=op.f("fk_audit_logs_gym_id_gyms"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index(op.f("ix_audit_logs_action"), "audit_logs", ["action"])
    op.create_index(op.f("ix_audit_logs_actor_user_id"), "audit_logs", ["actor_user_id"])
    op.create_index("ix_audit_logs_gym_id_occurred_at", "audit_logs", ["gym_id", "occurred_at"])

    _execute_script(RLS_FUNCTIONS)
    _execute_script(RLS_POLICIES)


def downgrade() -> None:
    # Policies whose expressions reference *other* tables must go first; the remaining
    # policies are dropped together with their tables.
    op.execute("DROP POLICY IF EXISTS organizations_select ON organizations")
    op.execute("DROP POLICY IF EXISTS gyms_select ON gyms")
    for table in (
        "audit_logs",
        "refresh_tokens",
        "auth_sessions",
        "staff_invitations",
        "gym_memberships",
        "gyms",
        "organizations",
        "users",
    ):
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS app_invitation_token_hash()")
    op.execute("DROP FUNCTION IF EXISTS app_current_gym_id()")
    op.execute("DROP FUNCTION IF EXISTS app_current_user_id()")
