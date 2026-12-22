"""One free fixed file for every student

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_orders_free",
        "orders",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("tariff = 'free' AND status <> 'cancelled'"),
    )


def downgrade() -> None:
    op.drop_index("uq_orders_free", table_name="orders")
