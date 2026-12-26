"""Create administrator credentials, separate from application keys.

Revision ID: 0007_admin_credentials
Revises: 0006_credential_revoked_at
"""

import sqlalchemy as sa

from alembic import op

revision: str = "0007_admin_credentials"
down_revision: str | None = "0006_credential_revoked_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "admin_credentials",
        sa.Column("credential_id", sa.String(16), primary_key=True),
        # Who holds the key: a person or an automation account.
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("key_sha256", sa.String(64), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.current_timestamp(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("key_sha256", name="uq_admin_credentials_key_sha256"),
        sa.CheckConstraint(
            "length(key_sha256) = 64",
            name="ck_admin_credentials_digest_length",
        ),
        sa.CheckConstraint(
            "role IN ('admin', 'auditor')",
            name="ck_admin_credentials_role",
        ),
    )


def downgrade() -> None:
    op.drop_table("admin_credentials")
