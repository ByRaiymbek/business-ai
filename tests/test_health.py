from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import SQLAlchemyError


@pytest.mark.asyncio
async def test_live_endpoint(client) -> None:
    response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_ready_endpoint_when_database_is_available(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import health

    check_database = AsyncMock()
    monkeypatch.setattr(health, "check_database", check_database)

    response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    check_database.assert_awaited_once()


@pytest.mark.asyncio
async def test_ready_endpoint_when_database_is_unavailable(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import health

    check_database = AsyncMock(
        side_effect=SQLAlchemyError("database unavailable")
    )
    monkeypatch.setattr(health, "check_database", check_database)

    response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
