import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import nullcontext

from fastapi import HTTPException, Request
from sqlalchemy.exc import OperationalError

from sqlalchemy import text, Text, TypeDecorator, String
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

connect_args = {}
if settings.DATABASE_URL.startswith("sqlite"):
    connect_args.update(check_same_thread=False, timeout=20)

engine = create_async_engine(settings.DATABASE_URL, echo=False, connect_args=connect_args)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class JSONType(TypeDecorator):
    """Cross-dialect JSON stored as TEXT."""
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None:
            return json.dumps(value, ensure_ascii=False)
        return None

    def process_result_value(self, value, dialect):
        if value is not None:
            return json.loads(value)
        return None


class UUIDType(TypeDecorator):
    """Cross-dialect UUID stored as String(36)."""
    impl = String(36)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None:
            return str(value)
        return None

    def process_result_value(self, value, dialect):
        if value is not None:
            return str(value)
        return None


class Base(DeclarativeBase):
    pass


# SQLite admits a single writer across processes. Queue locally before
# checking out a connection so readers can still use the rest of the pool.
_sqlite_writer = asyncio.Lock()


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    writing = request.method in {"POST", "PUT", "PATCH", "DELETE"}
    serialized = writing and engine.dialect.name == "sqlite"
    async with _sqlite_writer if serialized else nullcontext():
        async with async_session() as session:
            yield session



async def begin_write(db: AsyncSession) -> None:
    """Acquire the SQLite writer before a read-modify-write transaction.

    PostgreSQL callers lock only the participant or experiment row instead.
    """
    if db.get_bind().dialect.name == "sqlite":
        try:
            await db.execute(text("BEGIN IMMEDIATE"))
        except OperationalError as exc:
            if "database is locked" not in str(exc.orig):
                raise
            raise HTTPException(503, "数据库繁忙，请稍后重试", headers={"Retry-After": "1"}) from exc
