from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


def write_audit(
    session: AsyncSession, actor: str, action: str, object_type: str, object_id: int | str
) -> None:
    """Saved together with the change itself. Names and contents never go here."""
    session.add(
        AuditLog(actor=actor, action=action, object_type=object_type, object_id=str(object_id))
    )
