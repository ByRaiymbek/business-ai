from enum import Enum

from sqlalchemy import Enum as SQLAlchemyEnum


class MembershipRole(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


membership_role_type = SQLAlchemyEnum(
    MembershipRole,
    name="membership_role",
    values_callable=lambda enum_type: [role.value for role in enum_type],
    create_constraint=True,
)
