"""A notice may wait, so that a mistake of the administrator can be undone first

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notices", sa.Column("send_after", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("notices", "send_after")
