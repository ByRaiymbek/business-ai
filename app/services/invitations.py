import secrets
import uuid
from datetime import datetime

from app.models import Invitation, MembershipRole, Organization


def build_invitation(
    *,
    email: str,
    role: MembershipRole,
    expires_at: datetime,
    organization_id: uuid.UUID | None = None,
    organization: Organization | None = None,
) -> tuple[Invitation, str]:
    token = secrets.token_urlsafe(32)
    invitation = Invitation(
        token=token,
        email=email,
        role=role,
        expires_at=expires_at,
        organization_id=organization_id,
        organization=organization,
    )
    return invitation, token
