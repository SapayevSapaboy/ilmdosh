"""Progress of checks, feedback and template requests

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    op.add_column("checks", _created_at())
    op.add_column("checks", sa.Column("page_count", sa.Integer()))
    op.add_column("checks", sa.Column("report_key", sa.String(300)))
    op.add_column(
        "checks", sa.Column("converted", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column("checks", sa.Column("message_id", sa.BigInteger()))
    op.add_column(
        "checks", sa.Column("shown_status", sa.String(16), server_default="queued", nullable=False)
    )
    op.create_index("ix_checks_shown_status", "checks", ["shown_status"])
    op.add_column(
        "issues", sa.Column("count", sa.Integer(), server_default=sa.text("1"), nullable=False)
    )

    op.create_table(
        "feedback",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("check_id", sa.Integer()),
        sa.Column("useful", sa.Boolean()),
        sa.Column("would_buy", sa.Boolean()),
        sa.Column("price", sa.Integer(), comment="Asked price, UZS (so'm)"),
        _created_at(),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_feedback_user_id_users"),
        sa.ForeignKeyConstraint(
            ["check_id"], ["checks.id"], name="fk_feedback_check_id_checks", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_feedback"),
        sa.UniqueConstraint("check_id", name="uq_feedback_check_id"),
    )
    op.create_index("ix_feedback_user_id", "feedback", ["user_id"])

    op.create_table(
        "template_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("university_name", sa.String(300), nullable=False),
        sa.Column("file_key", sa.String(300)),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_template_requests_user_id_users"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_template_requests"),
    )
    op.create_index("ix_template_requests_user_id", "template_requests", ["user_id"])


def downgrade() -> None:
    op.drop_table("template_requests")
    op.drop_table("feedback")
    op.drop_column("issues", "count")
    op.drop_index("ix_checks_shown_status", table_name="checks")
    for name in (
        "shown_status",
        "message_id",
        "converted",
        "report_key",
        "page_count",
        "created_at",
    ):
        op.drop_column("checks", name)
