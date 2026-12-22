"""The nickname of a student, the last activity and the moment the bot was stopped

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("username", sa.String(32)))
    op.add_column("users", sa.Column("seen_at", sa.DateTime(timezone=True)))
    op.add_column("users", sa.Column("left_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    for name in ("left_at", "seen_at", "username"):
        op.drop_column("users", name)
