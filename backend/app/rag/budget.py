"""Reserve before sending. Commit independently of the user's chat transaction."""

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.auth.dependencies import set_hospital_context
from app.core.config import Settings
from app.db.base import Base


class Daily(Base):
    __tablename__ = "generation_daily"
    day: Mapped[date] = mapped_column(primary_key=True)
    tokens: Mapped[int] = mapped_column(BigInteger)


class Charge(Base):
    __tablename__ = "generation_charges"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    hospital_id: Mapped[UUID]
    membership_id: Mapped[UUID]
    day: Mapped[date]
    reserved: Mapped[int]
    reported: Mapped[int | None] = mapped_column(BigInteger)


class BudgetExceeded(RuntimeError):
    pass


async def lock(db: AsyncSession) -> None:
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(711035117)"))


class Budget:
    def __init__(self, engine: AsyncEngine, settings: Settings, hospital: UUID, member: UUID):
        self.engine = engine
        self.settings = settings
        self.hospital = hospital
        self.member = member

    async def reserve(self, amount: int) -> UUID:
        if not 0 < amount <= self.settings.rag_request_tokens:
            raise BudgetExceeded("request_token_limit")
        key = uuid4()
        async with AsyncSession(self.engine) as db, db.begin():
            await set_hospital_context(db, self.hospital)
            await lock(db)
            day = datetime.now(UTC).date()
            total = await db.scalar(
                select(func.sum(Daily.tokens)).where(Daily.day.between(day.replace(day=1), day))
            )
            row = await db.get(Daily, day)
            if (total or 0) + amount > self.settings.rag_monthly_tokens or (
                (row.tokens if row else 0) + amount > self.settings.rag_daily_tokens
            ):
                raise BudgetExceeded("generation_budget_exhausted")
            if row:
                row.tokens += amount
            else:
                db.add(Daily(day=day, tokens=amount))
            db.add(
                Charge(
                    id=key,
                    hospital_id=self.hospital,
                    membership_id=self.member,
                    day=day,
                    reserved=amount,
                )
            )
        return key

    async def settle(self, key: UUID, usage: Any) -> None:
        actual = usage.get("total_tokens") if isinstance(usage, dict) else None
        if type(actual) is not int or not 0 < actual < 10**15:
            return
        async with AsyncSession(self.engine) as db, db.begin():
            await set_hospital_context(db, self.hospital)
            await lock(db)
            item = await db.get(Charge, key)
            if (
                item is None
                or item.reported is not None
                or item.hospital_id != self.hospital
                or item.membership_id != self.member
            ):
                return
            row = await db.get(Daily, item.day)
            if row is None:
                raise RuntimeError("missing daily reservation")
            row.tokens += actual - item.reserved
            item.reported = actual


async def summary(db: AsyncSession, hospital: UUID, settings: Settings) -> dict[str, Any]:
    today = datetime.now(UTC).date()
    rows = (
        await db.execute(
            select(
                Charge.membership_id,
                Charge.day,
                func.sum(func.coalesce(Charge.reported, Charge.reserved)),
                func.sum(Charge.reported),
            )
            .where(Charge.hospital_id == hospital, Charge.day.between(today.replace(day=1), today))
            .group_by(Charge.membership_id, Charge.day)
        )
    ).all()
    members: dict[str, int] = {}
    daily = reported = 0
    for member, day, count, actual in rows:
        members[str(member)] = members.get(str(member), 0) + int(count)
        reported += int(actual or 0)
        if day == today:
            daily += int(count)
    monthly = sum(members.values())
    return dict(
        day=today.isoformat(),
        daily=daily,
        monthly=monthly,
        unconfirmed=monthly - reported,
        daily_limit=settings.rag_daily_tokens,
        monthly_limit=settings.rag_monthly_tokens,
        request_limit=settings.rag_request_tokens,
        members=members,
    )
