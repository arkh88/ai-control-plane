"""Record when an API credential was revoked.

Revision ID: 0006_credential_revoked_at
Revises: 0005_credential_expiry
"""

import sqlalchemy as sa

from alembic import op

revision: str = "0006_credential_revoked_at"
down_revision: str | None = "0005_credential_expiry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Set by `python -m app.cli revoke-key`; NULL while the key is in use.
    op.add_column(
        "api_credentials",
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("api_credentials") as batch:
        batch.drop_column("revoked_at")
