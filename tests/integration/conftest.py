import os
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.db.base import Base
import app.models

TEST_DATABASE = "business_ai_test"
TEST_DATABASE_OWNER = "business_ai_test_owner"
TEST_DATABASE_HOSTS = {"127.0.0.1", "::1"}


@pytest.fixture
async def postgres_session() -> AsyncIterator[AsyncSession]:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip(
            "Set TEST_DATABASE_URL for the dedicated "
            f"{TEST_DATABASE} database to run PostgreSQL integration tests"
        )

    url = make_url(database_url)
    if url.get_backend_name() != "postgresql":
        pytest.fail("TEST_DATABASE_URL must point to PostgreSQL")
    if url.database != TEST_DATABASE:
        pytest.fail(
            f"TEST_DATABASE_URL must target the dedicated {TEST_DATABASE} database"
        )
    if url.username != TEST_DATABASE_OWNER:
        pytest.fail(
            f"TEST_DATABASE_URL must authenticate as {TEST_DATABASE_OWNER}"
        )
    if url.host not in TEST_DATABASE_HOSTS:
        pytest.fail("TEST_DATABASE_URL must use a loopback database host")

    engine = create_async_engine(database_url, poolclass=NullPool)
    schema_name = f"test_schema_{uuid.uuid4().hex}"

    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(
                    text(f'CREATE SCHEMA "{schema_name}"')
                )
                await connection.execute(
                    text(f'SET LOCAL search_path TO "{schema_name}"')
                )
                await connection.run_sync(Base.metadata.create_all)

                session_factory = async_sessionmaker(
                    bind=connection,
                    expire_on_commit=False,
                )
                async with session_factory() as session:
                    yield session
            finally:
                if transaction.is_active:
                    await transaction.rollback()
    finally:
        await engine.dispose()
