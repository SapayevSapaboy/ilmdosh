"""Administrators, trials of templates, access to files, requests and daily numbers

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

OLD_KINDS = "'admin_refund', 'admin_review', 'admin_refunded', 'student_refund', 'student_refunded'"
NEW_KINDS = OLD_KINDS + ", 'request_done', 'request_rejected', 'file_access'"
REQUEST_STATUSES = "'new', 'in_progress', 'done', 'rejected'"
CHECK_STATUSES = "'queued', 'running', 'done', 'failed'"


def _time(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True))


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _count(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), server_default=sa.text("0"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "admins",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("login", sa.String(64), nullable=False),
        sa.Column("password_hash", sa.String(300), nullable=False),
        sa.Column("totp_secret", sa.String(64), nullable=False),
        sa.Column("totp_step", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        _created_at(),
        sa.CheckConstraint("role IN ('admin', 'operator')", name=op.f("ck_admins_role")),
        sa.PrimaryKeyConstraint("id", name="pk_admins"),
        sa.UniqueConstraint("login", name="uq_admins_login"),
    )
    op.create_table(
        "template_trials",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("template_id", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("file_key", sa.String(300)),
        sa.Column("report_key", sa.String(300)),
        sa.Column("status", sa.String(32), server_default="queued", nullable=False),
        _time("started_at"),
        sa.Column("error", sa.String(64)),
        _count("issues_count"),
        sa.Column("page_count", sa.Integer()),
        _created_at(),
        sa.CheckConstraint(f"status IN ({CHECK_STATUSES})", name=op.f("ck_template_trials_status")),
        sa.ForeignKeyConstraint(
            ["template_id"], ["templates.id"], name="fk_template_trials_template_id_templates"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_template_trials"),
    )
    op.create_index("ix_template_trials_template_id", "template_trials", ["template_id"])
    op.create_table(
        "file_access",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), server_default="asked", nullable=False),
        _time("answered_at"),
        _created_at(),
        sa.CheckConstraint(
            "status IN ('asked', 'allowed', 'denied')", name=op.f("ck_file_access_status")
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name="fk_file_access_document_id_documents",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_file_access"),
    )
    op.create_index("ix_file_access_document_id", "file_access", ["document_id"])
    op.create_table(
        "daily_checks",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("template_id", sa.Integer(), nullable=False),
        _count("done"),
        _count("failed"),
        sa.ForeignKeyConstraint(
            ["template_id"], ["templates.id"], name="fk_daily_checks_template_id_templates"
        ),
        sa.PrimaryKeyConstraint("day", "template_id", name="pk_daily_checks"),
    )
    # Works that are not deleted yet.
    op.execute(
        "INSERT INTO daily_checks (day, template_id, done, failed) "
        "SELECT (c.finished_at AT TIME ZONE 'Asia/Tashkent')::date, d.template_id, "
        "count(*) FILTER (WHERE c.status = 'done'), count(*) FILTER (WHERE c.status = 'failed') "
        "FROM checks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.status IN ('done', 'failed') AND c.finished_at IS NOT NULL GROUP BY 1, 2"
    )

    op.add_column(
        "template_requests",
        sa.Column("status", sa.String(32), server_default="new", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_template_requests_status"), "template_requests", f"status IN ({REQUEST_STATUSES})"
    )
    op.add_column("template_requests", sa.Column("university_id", sa.Integer()))
    op.create_foreign_key(
        "fk_template_requests_university_id_universities",
        "template_requests",
        "universities",
        ["university_id"],
        ["id"],
    )
    op.add_column("template_requests", _time("closed_at"))

    op.add_column("checks", sa.Column("error_detail", sa.String(200)))
    op.add_column("fixes", sa.Column("error_detail", sa.String(200)))

    op.alter_column("notices", "order_id", nullable=True)
    op.add_column("notices", sa.Column("request_id", sa.Integer()))
    op.add_column("notices", sa.Column("access_id", sa.Integer()))
    op.create_foreign_key(
        "fk_notices_request_id_template_requests",
        "notices",
        "template_requests",
        ["request_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_notices_access_id_file_access",
        "notices",
        "file_access",
        ["access_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint(op.f("ck_notices_kind"), "notices", type_="check")
    op.create_check_constraint(op.f("ck_notices_kind"), "notices", f"kind IN ({NEW_KINDS})")


def downgrade() -> None:
    op.execute(f"DELETE FROM notices WHERE kind NOT IN ({OLD_KINDS})")
    op.drop_constraint(op.f("ck_notices_kind"), "notices", type_="check")
    op.create_check_constraint(op.f("ck_notices_kind"), "notices", f"kind IN ({OLD_KINDS})")
    op.drop_constraint("fk_notices_access_id_file_access", "notices", type_="foreignkey")
    op.drop_constraint("fk_notices_request_id_template_requests", "notices", type_="foreignkey")
    op.drop_column("notices", "access_id")
    op.drop_column("notices", "request_id")
    op.alter_column("notices", "order_id", nullable=False)
    op.drop_column("fixes", "error_detail")
    op.drop_column("checks", "error_detail")
    op.drop_column("template_requests", "closed_at")
    op.drop_constraint(
        "fk_template_requests_university_id_universities", "template_requests", type_="foreignkey"
    )
    op.drop_column("template_requests", "university_id")
    op.drop_constraint(op.f("ck_template_requests_status"), "template_requests", type_="check")
    op.drop_column("template_requests", "status")
    for name in ("daily_checks", "file_access", "template_trials", "admins"):
        op.drop_table(name)
