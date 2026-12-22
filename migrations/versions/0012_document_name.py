"""The name of the file that the student sent

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("file_name", sa.String(255)))


def downgrade() -> None:
    op.drop_column("documents", "file_name")
