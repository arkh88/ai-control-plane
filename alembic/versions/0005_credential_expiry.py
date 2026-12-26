"""Add an optional expiry time to API credentials.

Revision ID: 0005_credential_expiry
Revises: 0004_governance_decisions
"""

import sqlalchemy as sa

from alembic import op

revision: str = "0005_credential_expiry"
down_revision: str | None = "0004_governance_decisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # NULL means the key does not expire; it can still be revoked.
    op.add_column(
        "api_credentials",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    # Batch mode lets SQLite (used in unit tests) drop the column too.
    with op.batch_alter_table("api_credentials") as batch:
        batch.drop_column("expires_at")
