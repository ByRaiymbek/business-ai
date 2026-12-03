import os

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.integration

RUNTIME_ROLE = "business_ai_runtime"
TEST_DATABASE = "business_ai_test"
APPLICATION_TABLES = (
    "organizations",
    "users",
    "organization_members",
    "invitations",
)
TEST_DATABASE_HOSTS = {"127.0.0.1", "::1"}


@pytest.mark.asyncio
async def test_runtime_role_has_only_expected_database_privileges() -> None:
    database_url = os.environ.get("TEST_RUNTIME_DATABASE_URL")
    if not database_url:
        pytest.skip(
            "Set TEST_RUNTIME_DATABASE_URL for the dedicated "
            f"{TEST_DATABASE} database to verify runtime-role privileges"
        )

    url = make_url(database_url)
    if url.get_backend_name() != "postgresql":
        pytest.fail("TEST_RUNTIME_DATABASE_URL must point to PostgreSQL")
    if url.database != TEST_DATABASE:
        pytest.fail(
            f"TEST_RUNTIME_DATABASE_URL must target the dedicated "
            f"{TEST_DATABASE} database"
        )
    if url.username != RUNTIME_ROLE:
        pytest.fail(
            f"TEST_RUNTIME_DATABASE_URL must authenticate as {RUNTIME_ROLE}"
        )
    if url.host not in TEST_DATABASE_HOSTS:
        pytest.fail("TEST_RUNTIME_DATABASE_URL must use a loopback database host")

    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            role = (
                await connection.execute(
                    text(
                        """
                        SELECT current_user AS authenticated_role,
                               rolname, rolsuper, rolbypassrls, rolinherit,
                               rolreplication,
                               rolcreaterole, rolcreatedb
                        FROM pg_roles
                        WHERE rolname = current_user
                        """
                    )
                )
            ).one()

            assert role.authenticated_role == RUNTIME_ROLE
            assert role.rolname == RUNTIME_ROLE
            assert role.rolsuper is False
            assert role.rolbypassrls is False
            assert role.rolinherit is False
            assert role.rolreplication is False
            assert role.rolcreaterole is False
            assert role.rolcreatedb is False

            database_create = await connection.scalar(
                text(
                    """
                    SELECT has_database_privilege(
                        current_user, current_database(), 'CREATE'
                    )
                    """
                )
            )
            assert database_create is False

            schema_create = await connection.scalar(
                text(
                    """
                    SELECT has_schema_privilege(
                        current_user, 'public', 'CREATE'
                    )
                    """
                )
            )
            assert schema_create is False

            table_privileges = (
                await connection.execute(
                    text(
                        """
                        SELECT expected.table_name,
                               c.oid IS NOT NULL AS object_exists,
                               has_table_privilege(current_user, c.oid, 'SELECT')
                                   AS can_select,
                               has_table_privilege(current_user, c.oid, 'INSERT')
                                   AS can_insert,
                               has_table_privilege(current_user, c.oid, 'UPDATE')
                                   AS can_update,
                               has_table_privilege(current_user, c.oid, 'DELETE')
                                   AS can_delete,
                               has_table_privilege(current_user, c.oid, 'TRUNCATE')
                                   AS can_truncate,
                               has_table_privilege(current_user, c.oid, 'REFERENCES')
                                   AS can_reference,
                               has_table_privilege(current_user, c.oid, 'TRIGGER')
                                   AS can_trigger
                        FROM (VALUES
                            ('organizations'),
                            ('users'),
                            ('organization_members'),
                            ('invitations')
                        ) AS expected(table_name)
                        LEFT JOIN pg_class AS c
                            ON c.relname = expected.table_name
                           AND c.relnamespace = 'public'::regnamespace
                           AND c.relkind IN ('r', 'p')
                        ORDER BY expected.table_name
                        """
                    )
                )
            ).mappings().all()

            assert {row["table_name"] for row in table_privileges} == set(
                APPLICATION_TABLES
            )
            for table in table_privileges:
                assert table["object_exists"] is True
                assert table["can_select"] is True
                assert table["can_insert"] is True
                assert table["can_update"] is True
                assert table["can_delete"] is True
                assert table["can_truncate"] is False
                assert table["can_reference"] is False
                assert table["can_trigger"] is False

            alembic_privileges = (
                await connection.execute(
                    text(
                        """
                        SELECT c.oid IS NOT NULL AS object_exists,
                               has_table_privilege(current_user, c.oid, 'SELECT')
                                   AS can_select,
                               has_table_privilege(current_user, c.oid, 'INSERT')
                                   AS can_insert,
                               has_table_privilege(current_user, c.oid, 'UPDATE')
                                   AS can_update,
                               has_table_privilege(current_user, c.oid, 'DELETE')
                                   AS can_delete,
                               has_table_privilege(current_user, c.oid, 'TRUNCATE')
                                   AS can_truncate,
                               has_table_privilege(current_user, c.oid, 'REFERENCES')
                                   AS can_reference,
                               has_table_privilege(current_user, c.oid, 'TRIGGER')
                                   AS can_trigger
                        FROM pg_class AS c
                        JOIN pg_namespace AS n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public'
                          AND c.relname = 'alembic_version'
                          AND c.relkind IN ('r', 'p')
                        """
                    )
                )
            ).mappings().one()

            assert alembic_privileges["object_exists"] is True
            assert all(
                alembic_privileges[privilege] is False
                for privilege in (
                    "can_select",
                    "can_insert",
                    "can_update",
                    "can_delete",
                    "can_truncate",
                    "can_reference",
                    "can_trigger",
                )
            )

            owned_tables = (
                await connection.execute(
                    text(
                        """
                        SELECT c.relname AS object_name,
                               pg_get_userbyid(c.relowner) AS owner
                        FROM pg_class AS c
                        JOIN pg_namespace AS n ON n.oid = c.relnamespace
                        WHERE n.nspname = 'public'
                          AND c.relname IN (
                              'organizations', 'users', 'organization_members',
                              'invitations', 'alembic_version'
                          )
                          AND c.relkind IN ('r', 'p')
                        """
                    )
                )
            ).mappings().all()

            assert {row["object_name"] for row in owned_tables} == {
                *APPLICATION_TABLES,
                "alembic_version",
            }
            assert all(row["owner"] != RUNTIME_ROLE for row in owned_tables)

            owned_types = (
                await connection.execute(
                    text(
                        """
                        SELECT t.typname AS object_name,
                               pg_get_userbyid(t.typowner) AS owner
                        FROM pg_type AS t
                        JOIN pg_namespace AS n ON n.oid = t.typnamespace
                        WHERE n.nspname = 'public'
                          AND t.typname = 'membership_role'
                        """
                    )
                )
            ).mappings().all()

            assert [row["object_name"] for row in owned_types] == [
                "membership_role"
            ]
            assert all(row["owner"] != RUNTIME_ROLE for row in owned_types)

            memberships = (
                await connection.execute(
                    text(
                        """
                        WITH RECURSIVE role_memberships(role_oid, path) AS (
                            SELECT m.roleid, ARRAY[m.member, m.roleid]
                            FROM pg_auth_members AS m
                            WHERE m.member = (
                                SELECT oid FROM pg_roles
                                WHERE rolname = current_user
                            )
                          UNION ALL
                            SELECT m.roleid,
                                   role_memberships.path || m.roleid
                            FROM role_memberships
                            JOIN pg_auth_members AS m
                              ON m.member = role_memberships.role_oid
                            WHERE NOT m.roleid = ANY(role_memberships.path)
                        )
                        SELECT pg_get_userbyid(role_oid) AS granted_role
                        FROM role_memberships
                        """
                    )
                )
            ).all()

            assert memberships == []
    finally:
        await engine.dispose()
