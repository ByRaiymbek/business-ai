from datetime import datetime, timezone
import uuid

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Invitation,
    MembershipRole,
    Organization,
    OrganizationMember,
    User,
)
from app.services.invitations import build_invitation

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_postgres_schema_types_and_database_cascades(
    postgres_session: AsyncSession,
) -> None:
    organization = Organization(name="Acme", slug="acme")
    user = User(email="user@example.com", hashed_password="hash")
    membership = OrganizationMember(
        organization=organization,
        user=user,
        role=MembershipRole.OWNER,
    )
    invitation, plaintext_token = build_invitation(
        organization=organization,
        email="invitee@example.com",
        role=MembershipRole.MEMBER,
        expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
    )
    postgres_session.add_all(
        [organization, user, membership, invitation]
    )
    await postgres_session.flush()

    assert isinstance(organization.id, uuid.UUID)
    assert invitation.token_hash != plaintext_token
    assert invitation.created_at.tzinfo is not None
    assert invitation.expires_at.tzinfo is not None

    await postgres_session.execute(
        delete(Organization).where(Organization.id == organization.id)
    )
    await postgres_session.flush()

    assert (
        await postgres_session.scalar(
            select(func.count()).select_from(OrganizationMember)
        )
        == 0
    )
    assert (
        await postgres_session.scalar(
            select(func.count()).select_from(Invitation)
        )
        == 0
    )
