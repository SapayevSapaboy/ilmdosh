"""approved template requires a source

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        op.f("ck_templates_approved_source"),
        "templates",
        "status <> 'approved' OR (source_name IS NOT NULL AND source_date IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_templates_approved_source"), "templates", type_="check")
