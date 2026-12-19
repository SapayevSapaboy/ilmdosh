"""Room for encrypted codes of the panel. app.encrypt_stored encrypts the existing ones

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("admins", "totp_secret", type_=sa.String(300))


def downgrade() -> None:
    # Fails while encrypted codes are there: the old program could not read them anyway.
    op.alter_column("admins", "totp_secret", type_=sa.String(64))
