import uuid
from collections.abc import Iterator
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, delete, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.tokens import hash_invitation_token
from app.db.base import Base
from app.models import (
    Invitation,
    MembershipRole,
    Organization,
    OrganizationMember,
    User,
)
from app.services.invitations import build_invitation


@pytest.fixture
def db_session() -> Iterator[Session]:
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.mark.parametrize("invalid_foreign_key", ["organization_id", "user_id"])
def test_membership_foreign_keys_are_independently_enforced(
    db_session: Session,
    invalid_foreign_key: str,
) -> None:
    organization = Organization(name="Acme", slug="acme")
    user = User(email="user@example.com", hashed_password="hash")
    db_session.add_all([organization, user])
    db_session.commit()

    membership = OrganizationMember(
        organization_id=(
            uuid.uuid4()
            if invalid_foreign_key == "organization_id"
            else organization.id
        ),
        user_id=(
            uuid.uuid4() if invalid_foreign_key == "user_id" else user.id
        ),
        role=MembershipRole.MEMBER,
    )
    db_session.add(membership)

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_organization_delete_cascades_to_memberships_and_invitations(
    db_session: Session,
) -> None:
    organization = Organization(name="Acme", slug="acme")
    user = User(email="user@example.com", hashed_password="hash")
    membership = OrganizationMember(
        organization=organization,
        user=user,
        role=MembershipRole.OWNER,
    )
    invitation, _ = build_invitation(
        organization=organization,
        email="invitee@example.com",
        role=MembershipRole.MEMBER,
        expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
    )
    db_session.add_all([organization, user, membership, invitation])
    db_session.commit()

    db_session.execute(
        delete(Organization).where(Organization.id == organization.id)
    )
    db_session.commit()

    assert (
        db_session.scalar(
            select(func.count()).select_from(OrganizationMember)
        )
        == 0
    )
    assert (
        db_session.scalar(select(func.count()).select_from(Invitation)) == 0
    )


def test_user_delete_cascades_to_memberships(db_session: Session) -> None:
    organization = Organization(name="Acme", slug="acme")
    user = User(email="user@example.com", hashed_password="hash")
    membership = OrganizationMember(
        organization=organization,
        user=user,
        role=MembershipRole.MEMBER,
    )
    db_session.add_all([organization, user, membership])
    db_session.commit()

    db_session.execute(delete(User).where(User.id == user.id))
    db_session.commit()

    assert (
        db_session.scalar(
            select(func.count()).select_from(OrganizationMember)
        )
        == 0
    )


def test_user_email_normalization_and_database_uniqueness(
    db_session: Session,
) -> None:
    user = User(email="  Person@Example.com ", hashed_password="hash")
    assert user.email == "person@example.com"
    db_session.add(user)
    db_session.commit()

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                "INSERT INTO users (id, email, hashed_password) "
                "VALUES (:id, :email, :hashed_password)"
            ),
            {
                "id": uuid.uuid4().hex,
                "email": "person@example.com",
                "hashed_password": "hash",
            },
        )


def test_user_email_database_check_rejects_non_normalized_direct_insert(
    db_session: Session,
) -> None:
    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                "INSERT INTO users (id, email, hashed_password) "
                "VALUES (:id, :email, :hashed_password)"
            ),
            {
                "id": uuid.uuid4().hex,
                "email": "Person@Example.com",
                "hashed_password": "hash",
            },
        )


def test_invitation_factory_hashes_token_before_persistence(
    db_session: Session,
) -> None:
    organization = Organization(name="Acme", slug="acme")
    db_session.add(organization)
    db_session.flush()

    invitation, plaintext_token = build_invitation(
        organization_id=organization.id,
        email="invitee@example.com",
        role=MembershipRole.ADMIN,
        expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
    )

    expected_hash = hash_invitation_token(plaintext_token)
    assert invitation.token_hash == expected_hash
    assert plaintext_token not in invitation.token_hash

    db_session.add(invitation)
    db_session.commit()
    stored_hash = db_session.scalar(
        text("SELECT token_hash FROM invitations WHERE id = :id"),
        {"id": invitation.id.hex},
    )
    assert stored_hash == expected_hash
    assert plaintext_token not in stored_hash


def test_invitation_rejects_plaintext_hash_assignment() -> None:
    organization = Organization(name="Acme", slug="acme")
    invitation, _ = build_invitation(
        organization=organization,
        email="invitee@example.com",
        role=MembershipRole.ADMIN,
        expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
    )

    with pytest.raises(ValueError, match="SHA-256"):
        invitation.token_hash = "raw-token"


def test_invitation_token_hash_is_unique(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    organization = Organization(name="Acme", slug="acme")
    db_session.add(organization)
    db_session.flush()

    monkeypatch.setattr(
        "app.services.invitations.secrets.token_urlsafe",
        lambda _: "same-token",
    )
    first, _ = build_invitation(
        organization_id=organization.id,
        email="first@example.com",
        role=MembershipRole.MEMBER,
        expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
    )
    duplicate, _ = build_invitation(
        organization_id=organization.id,
        email="second@example.com",
        role=MembershipRole.MEMBER,
        expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
    )
    db_session.add(first)
    db_session.commit()

    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
