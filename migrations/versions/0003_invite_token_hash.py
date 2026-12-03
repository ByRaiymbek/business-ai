"""Require unique invitation token hashes.

Revision ID: 0003_invite_token_hash
Revises: 0002_initial_schema
"""
from alembic import op

revision = "0003_invite_token_hash"
down_revision = "0002_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_invitations_token_hash",
        "invitations",
        ["token_hash"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_invitations_token_hash",
        "invitations",
        type_="unique",
    )
