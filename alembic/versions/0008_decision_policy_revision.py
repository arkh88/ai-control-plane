"""Record which policy bundle revision produced each decision.

Revision ID: 0008_decision_policy_revision
Revises: 0007_admin_credentials
"""

import sqlalchemy as sa

from alembic import op

revision: str = "0008_decision_policy_revision"
down_revision: str | None = "0007_admin_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # "sha256:<64 hex>" from the bundle manifest, or "not_reported" when OPA
    # gave no trusted decision. NULL only for rows written before P11.
    op.add_column(
        "decisions",
        sa.Column("policy_revision", sa.String(71), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("decisions") as batch:
        batch.drop_column("policy_revision")
