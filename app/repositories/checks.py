from datetime import date, datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Check, Complaint, DailyChecks, Document, Issue, Template, User
from app.models.enums import CheckStatus

ACTIVE = (CheckStatus.QUEUED, CheckStatus.RUNNING)


class CheckRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entity: Document | Check | Complaint) -> None:
        self._session.add(entity)
        await self._session.flush()

    async def add_issues(self, check_id: int, issues: list[Issue]) -> None:
        await self._session.execute(delete(Issue).where(Issue.check_id == check_id))
        for issue in issues:
            issue.check_id = check_id
        self._session.add_all(issues)
        await self._session.flush()

    async def count(self, day: date, template_id: int, done: int = 0, failed: int = 0) -> None:
        """Statistics that stay after the work itself is deleted."""
        statement = insert(DailyChecks).values(
            day=day, template_id=template_id, done=done, failed=failed
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=["day", "template_id"],
                set_={"done": DailyChecks.done + done, "failed": DailyChecks.failed + failed},
            )
        )

    async def locked(self, check_id: int) -> tuple[Check, Document] | None:
        """The check with its document. Nobody else changes them until the transaction ends."""
        query = (
            select(Check, Document)
            .join(Document, Document.id == Check.document_id)
            .where(Check.id == check_id)
            .with_for_update()
        )
        row = (await self._session.execute(query)).one_or_none()
        return tuple(row) if row else None

    async def locked_document(self, document_id: int) -> Document | None:
        return await self._session.get(Document, document_id, with_for_update=True)

    async def checks_of(self, document_id: int) -> list[Check]:
        query = select(Check).where(Check.document_id == document_id).order_by(Check.id)
        return list(await self._session.scalars(query))

    async def remove(self, document: Document) -> None:
        await self._session.delete(document)

    async def has_active(self, user_id: int) -> bool:
        query = (
            select(Check.id)
            .join(Document, Document.id == Check.document_id)
            .where(Document.user_id == user_id, Check.status.in_(ACTIVE))
            .limit(1)
        )
        return await self._session.scalar(query) is not None

    async def issues(self, check_id: int) -> list[Issue]:
        query = select(Issue).where(Issue.check_id == check_id).order_by(Issue.id)
        return list(await self._session.scalars(query))

    async def complaint(self, check_id: int) -> Complaint | None:
        return await self._session.scalar(select(Complaint).where(Complaint.check_id == check_id))

    async def view(self, check_id: int) -> tuple[Check, Document, User, Template] | None:
        query = (
            select(Check, Document, User, Template)
            .join(Document, Document.id == Check.document_id)
            .join(User, User.id == Document.user_id)
            .join(Template, Template.id == Document.template_id)
            .where(Check.id == check_id)
        )
        row = (await self._session.execute(query)).one_or_none()
        return tuple(row) if row else None

    async def latest_of_user(self, user_id: int, limit: int) -> list[int]:
        """Ids of checks, the newest first."""
        query = (
            select(Check.id)
            .join(Document, Document.id == Check.document_id)
            .where(Document.user_id == user_id)
            .order_by(Check.id.desc())
            .limit(limit)
        )
        return list(await self._session.scalars(query))

    async def not_shown(self, limit: int) -> list[int]:
        """Checks whose progress message is out of date."""
        unfinished = ["", *(status.value for status in ACTIVE)]
        query = (
            select(Check.id)
            .where(Check.shown_status.in_(unfinished), Check.status != Check.shown_status)
            .order_by(Check.id)
            .limit(limit)
        )
        return list(await self._session.scalars(query))

    async def queued_before(self, moment: datetime) -> list[int]:
        query = select(Check.id).where(
            Check.status == CheckStatus.QUEUED, Check.created_at < moment
        )
        return list(await self._session.scalars(query.order_by(Check.id)))

    async def running_before(self, moment: datetime) -> list[int]:
        query = select(Check.id).where(
            Check.status == CheckStatus.RUNNING, Check.started_at < moment
        )
        return list(await self._session.scalars(query))

    async def expired_documents(self, moment: datetime, limit: int) -> list[int]:
        query = select(Document.id).where(Document.delete_at <= moment).order_by(Document.delete_at)
        return list(await self._session.scalars(query.limit(limit)))
