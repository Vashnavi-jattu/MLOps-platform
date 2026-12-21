"""API token expiry (MF-076).

Adds ``api_tokens.expires_at``. Existing tokens keep no expiry, so they
work as before until they are revoked or replaced.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("api_tokens")}
    if "expires_at" not in columns:
        with op.batch_alter_table("api_tokens") as batch:
            batch.add_column(sa.Column("expires_at", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("api_tokens") as batch:
        batch.drop_column("expires_at")
