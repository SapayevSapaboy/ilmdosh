"""Orders, payments, fixed files and notices

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

PAYMENT_STATUSES = "'pending', 'paid', 'cancelled', 'refund_pending', 'refunded'"
FIX_STATUSES = "'queued', 'running', 'review', 'done', 'failed'"
NOTICE_KINDS = (
    "'admin_refund', 'admin_review', 'admin_refunded', 'student_refund', 'student_refunded'"
)


def _time(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True))


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def upgrade() -> None:
    op.add_column("orders", _created_at())
    op.add_column("orders", _time("paid_at"))
    op.add_column("orders", sa.Column("fingerprint", postgresql.JSONB()))
    op.add_column("orders", sa.Column("template_id", sa.Integer()))
    op.create_foreign_key(
        "fk_orders_template_id_templates", "orders", "templates", ["template_id"], ["id"]
    )

    op.add_column("payments", sa.Column("reference", sa.String(64)))
    op.add_column(
        "payments",
        sa.Column("provider_time", sa.BigInteger(), comment="Creation time at the provider, ms"),
    )
    op.add_column("payments", _time("performed_at"))
    op.add_column("payments", _time("cancelled_at"))
    op.add_column("payments", sa.Column("reason", sa.SmallInteger()))
    op.create_check_constraint(
        op.f("ck_payments_status"), "payments", f"status IN ({PAYMENT_STATUSES})"
    )
    op.create_check_constraint(op.f("ck_payments_positive_amount"), "payments", "amount > 0")
    op.create_index(
        "uq_payments_paid_order",
        "payments",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("status = 'paid'"),
    )

    op.create_table(
        "fixes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), server_default="queued", nullable=False),
        sa.Column("is_first", sa.Boolean(), nullable=False),
        sa.Column("tries", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error", sa.String(64)),
        sa.Column("similarity", sa.Float()),
        sa.Column("fixed_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("remaining_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("result_key", sa.String(300)),
        sa.Column("changes_key", sa.String(300)),
        _time("started_at"),
        _time("finished_at"),
        sa.Column("message_id", sa.BigInteger()),
        sa.Column("shown_status", sa.String(16), server_default="", nullable=False),
        _created_at(),
        sa.CheckConstraint(f"status IN ({FIX_STATUSES})", name=op.f("ck_fixes_status")),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name="fk_fixes_order_id_orders"),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_fixes_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fixes"),
    )
    for column in ("order_id", "document_id", "shown_status"):
        op.create_index(f"ix_fixes_{column}", "fixes", [column])
    op.create_index(
        "uq_fixes_active_order",
        "fixes",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running', 'review')"),
    )

    op.create_table(
        "notices",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("payment_id", sa.Integer()),
        sa.Column("fix_id", sa.Integer()),
        _time("sent_at"),
        _created_at(),
        sa.CheckConstraint(f"kind IN ({NOTICE_KINDS})", name=op.f("ck_notices_kind")),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], name="fk_notices_order_id_orders"),
        sa.ForeignKeyConstraint(
            ["payment_id"], ["payments.id"], name="fk_notices_payment_id_payments"
        ),
        sa.ForeignKeyConstraint(
            ["fix_id"], ["fixes.id"], name="fk_notices_fix_id_fixes", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_notices"),
    )
    op.create_index("ix_notices_sent_at", "notices", ["sent_at"])


def downgrade() -> None:
    op.drop_table("notices")
    op.drop_table("fixes")
    op.drop_index("uq_payments_paid_order", table_name="payments")
    op.drop_constraint(op.f("ck_payments_positive_amount"), "payments", type_="check")
    op.drop_constraint(op.f("ck_payments_status"), "payments", type_="check")
    for name in ("reason", "cancelled_at", "performed_at", "provider_time", "reference"):
        op.drop_column("payments", name)
    op.drop_constraint("fk_orders_template_id_templates", "orders", type_="foreignkey")
    for name in ("template_id", "fingerprint", "paid_at", "created_at"):
        op.drop_column("orders", name)
