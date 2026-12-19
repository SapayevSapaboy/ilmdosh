"""Complaints about results, and files that the student has confirmed to be a dissertation

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

OLD_KINDS = (
    "'admin_refund', 'admin_review', 'admin_refunded', 'student_refund', 'student_refunded', "
    "'request_done', 'request_rejected', 'file_access'"
)
NEW_KINDS = OLD_KINDS + ", 'admin_complaint'"


def upgrade() -> None:
    op.add_column(
        "checks", sa.Column("confirmed", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.alter_column("checks", "shown_status", server_default="")
    op.create_table(
        "complaints",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("check_id", sa.Integer(), nullable=False),
        sa.Column("comment", sa.String(1000)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["check_id"], ["checks.id"], name="fk_complaints_check_id_checks", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_complaints"),
        sa.UniqueConstraint("check_id", name="uq_complaints_check_id"),
    )
    op.add_column("notices", sa.Column("complaint_id", sa.Integer()))
    op.create_foreign_key(
        "fk_notices_complaint_id_complaints",
        "notices",
        "complaints",
        ["complaint_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint(op.f("ck_notices_kind"), "notices", type_="check")
    op.create_check_constraint(op.f("ck_notices_kind"), "notices", f"kind IN ({NEW_KINDS})")


def downgrade() -> None:
    op.execute(f"DELETE FROM notices WHERE kind NOT IN ({OLD_KINDS})")
    op.drop_constraint(op.f("ck_notices_kind"), "notices", type_="check")
    op.create_check_constraint(op.f("ck_notices_kind"), "notices", f"kind IN ({OLD_KINDS})")
    op.drop_constraint("fk_notices_complaint_id_complaints", "notices", type_="foreignkey")
    op.drop_column("notices", "complaint_id")
    op.drop_table("complaints")
    op.alter_column("checks", "shown_status", server_default="queued")
    op.drop_column("checks", "confirmed")
