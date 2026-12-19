"""Steps of plans, found sources and requests to the AI

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

STEPS = "'answers', 'variants', 'outline', 'goal', 'review', 'ready'"
CALL_STATUSES = "'started', 'done', 'refused', 'blocked', 'failed'"

PLAN_COLUMNS = ("guide", "review", "tasks", "goal", "outline", "questions", "step", "lang")
SOURCE_COLUMNS = ("origin", "url", "journal", "paragraph")


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    # Both tables have never been used before this revision.
    op.add_column("plans", _created_at())
    op.add_column("plans", sa.Column("direction", sa.Text(), nullable=False))
    op.add_column("plans", sa.Column("lang", sa.String(16), nullable=False))
    op.add_column(
        "plans", sa.Column("step", sa.String(32), server_default="answers", nullable=False)
    )
    op.create_check_constraint(op.f("ck_plans_step"), "plans", f"step IN ({STEPS})")
    op.add_column(
        "plans",
        sa.Column(
            "questions",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("plans", sa.Column("goal", sa.Text()))
    for name in ("outline", "tasks", "review", "guide"):
        op.add_column("plans", sa.Column(name, postgresql.JSONB()))

    op.add_column("sources", sa.Column("paragraph", sa.String(8), nullable=False))
    op.add_column("sources", sa.Column("journal", sa.Text()))
    op.add_column("sources", sa.Column("url", sa.Text(), nullable=False))
    op.add_column("sources", sa.Column("origin", sa.String(16), nullable=False))

    op.create_table(
        "ai_calls",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("step", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("cost_usd", sa.Numeric(12, 6)),
        _created_at(),
        sa.CheckConstraint(f"status IN ({CALL_STATUSES})", name=op.f("ck_ai_calls_status")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_ai_calls_user_id_users"),
        sa.PrimaryKeyConstraint("id", name="pk_ai_calls"),
    )
    op.create_index("ix_ai_calls_user_id_created_at", "ai_calls", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_table("ai_calls")
    for name in SOURCE_COLUMNS:
        op.drop_column("sources", name)
    op.drop_constraint(op.f("ck_plans_step"), "plans", type_="check")
    for name in (*PLAN_COLUMNS, "direction", "created_at"):
        op.drop_column("plans", name)
