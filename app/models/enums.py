from enum import StrEnum

from sqlalchemy import Enum


class UniversityType(StrEnum):
    STATE = "state"
    PRIVATE = "private"
    FOREIGN = "foreign"


class TemplateStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    ARCHIVED = "archived"


class CheckStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class OrderStatus(StrEnum):
    CREATED = "created"
    PAID = "paid"
    DELIVERED = "delivered"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    REFUND_PENDING = "refund_pending"
    REFUNDED = "refunded"


class PaymentStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    CANCELLED = "cancelled"
    REFUND_PENDING = "refund_pending"
    REFUNDED = "refunded"


class FixStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    # The administrator decides whether it is the same work.
    REVIEW = "review"
    DONE = "done"
    FAILED = "failed"


class NoticeKind(StrEnum):
    ADMIN_REFUND = "admin_refund"
    ADMIN_REVIEW = "admin_review"
    ADMIN_REFUNDED = "admin_refunded"
    ADMIN_COMPLAINT = "admin_complaint"
    STUDENT_REFUND = "student_refund"
    STUDENT_REFUNDED = "student_refunded"
    REQUEST_DONE = "request_done"
    REQUEST_REJECTED = "request_rejected"
    FILE_ACCESS = "file_access"


class PlanStep(StrEnum):
    """What the student does now."""

    ANSWERS = "answers"
    VARIANTS = "variants"
    OUTLINE = "outline"
    GOAL = "goal"
    REVIEW = "review"
    READY = "ready"


class AICallStatus(StrEnum):
    STARTED = "started"
    DONE = "done"
    # The student asked to write a text and the AI refused.
    REFUSED = "refused"
    # The answer broke the schema or the boundary and was not shown.
    BLOCKED = "blocked"
    FAILED = "failed"


class AdminRole(StrEnum):
    ADMIN = "admin"
    OPERATOR = "operator"


class RequestStatus(StrEnum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    REJECTED = "rejected"


class AccessStatus(StrEnum):
    ASKED = "asked"
    ALLOWED = "allowed"
    # Refused at once or taken back later.
    DENIED = "denied"


def enum_column(enum: type[StrEnum], name: str) -> Enum:
    """Store enum values as text guarded by a CHECK constraint."""
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda members: [m.value for m in members],
    )
