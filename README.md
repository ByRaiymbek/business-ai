# Business AI API

A minimal Python 3.12 backend foundation for a modular-monolith B2B SaaS. It
provides an asynchronous FastAPI application, PostgreSQL connectivity,
Alembic migrations, structured JSON logging, and health checks. Authentication,
business behavior, and AI integrations are intentionally not included.

## Requirements

- Python 3.12
- Docker Compose (for the existing PostgreSQL 16 + pgvector service)

The existing `docker-compose.yml`, `postgres_data` volume, and `.env` file are
preserved. `POSTGRES_USER` and `POSTGRES_PASSWORD` are only for the existing
Docker database bootstrap/admin account. FastAPI uses `POSTGRES_RUNTIME_USER`
and `POSTGRES_RUNTIME_PASSWORD`; Alembic uses `POSTGRES_MIGRATION_USER` and
`POSTGRES_MIGRATION_PASSWORD`. Both use `POSTGRES_DB`, optionally
`POSTGRES_HOST` (defaults to `localhost`), and `POSTGRES_PORT` (defaults to
`5432`). Credentials are not stored in application code.

## Run locally

From the project directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
docker compose up -d db
# Follow "Database role setup" in its documented order.
alembic upgrade head
# Apply runtime grants and verify effective privileges before continuing.
uvicorn app.main:app --reload
```

Sequence: read-only inspection; create only missing roles; set passwords only
for newly created roles; apply the required database/schema privileges and
remove old runtime default ACLs; transfer ownership of confirmed existing
objects; configure `.env`; preflight/install pgvector as described below; run
Alembic; grant runtime privileges; verify effective privileges; then start
FastAPI. Compose continues to use its existing `postgres_data` volume and
bootstrap/admin credentials.

## Database role setup

The official PostgreSQL image uses `POSTGRES_USER` only when initializing an
empty data directory. Changing that variable does not create roles or change
ownership in the existing `postgres_data` volume. Keep the existing
`POSTGRES_USER`, `POSTGRES_PASSWORD`, and volume. Connect to the running
database as its current admin:

```powershell
$composeEnv = @{}
Get-Content .env | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
        $composeEnv[$matches[1]] = $matches[2].Trim('"').Trim("'")
    }
}
docker compose exec -it db psql -U $composeEnv['POSTGRES_USER'] -d $composeEnv['POSTGRES_DB']
```

All SQL below is run at the interactive `psql` prompt. First inspect each role
independently, its memberships, and existing object ownership. Do not proceed
with an existing role until its attributes, all direct and transitive
memberships, and owned objects have been reviewed. Do not drop or recreate
roles, or reset an existing password. If an existing role or object has
unexpected attributes, memberships, or ownership, stop and resolve that
deliberately before continuing.

```sql
SELECT rolname, rolcanlogin, rolsuper, rolinherit, rolcreatedb,
       rolcreaterole, rolreplication, rolbypassrls
FROM pg_roles
WHERE rolname IN ('business_ai_runtime', 'business_ai_migrator');

SELECT pg_get_userbyid(member) AS member,
       pg_get_userbyid(roleid) AS granted_role,
       admin_option, inherit_option, set_option
FROM pg_auth_members
WHERE member IN (
    SELECT oid FROM pg_roles
    WHERE rolname IN ('business_ai_runtime', 'business_ai_migrator')
);

SELECT datname, pg_get_userbyid(datdba) AS owner
FROM pg_database
WHERE datname = current_database();

SELECT pg_describe_object(classid, objid, objsubid) AS owned_object
FROM pg_shdepend
WHERE refclassid = 'pg_authid'::regclass
  AND refobjid IN (
      SELECT oid FROM pg_roles
      WHERE rolname IN ('business_ai_runtime', 'business_ai_migrator')
  )
  AND deptype = 'o';

SELECT n.nspname, c.relname, pg_get_userbyid(c.relowner) AS owner
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN (
      'organizations', 'users', 'organization_members', 'invitations',
      'alembic_version'
  );
SELECT n.nspname, t.typname, pg_get_userbyid(t.typowner) AS owner
FROM pg_type AS t
JOIN pg_namespace AS n ON n.oid = t.typnamespace
WHERE n.nspname = 'public' AND t.typname = 'membership_role';
```

The membership query shows direct grants. To inspect every role reachable from
either application role and whether each membership path permits `SET ROLE`,
run:

```sql
WITH RECURSIVE memberships(start_role, member_oid, role_oid, depth, settable, path) AS (
    SELECT r.rolname, m.member, m.roleid, 1, m.set_option,
           ARRAY[m.member, m.roleid]
    FROM pg_auth_members AS m
    JOIN pg_roles AS r ON r.oid = m.member
    WHERE r.rolname IN ('business_ai_runtime', 'business_ai_migrator')
  UNION ALL
    SELECT memberships.start_role, m.member, m.roleid, memberships.depth + 1,
           memberships.settable AND m.set_option,
           memberships.path || m.roleid
    FROM memberships
    JOIN pg_auth_members AS m ON m.member = memberships.role_oid
    WHERE NOT m.roleid = ANY(memberships.path)
)
SELECT start_role, pg_get_userbyid(role_oid) AS reachable_role,
       depth, settable AS can_set_role
FROM memberships
ORDER BY start_role, depth, reachable_role;
```

`NOINHERIT` prevents automatic inheritance of membership privileges; it does
not by itself prevent `SET ROLE`. Neither application role should have
unexpected direct or transitive memberships; the expected result for both is
no membership rows. Do not grant either role membership in another role.

Create each missing application role independently. Run a block only when its
role is absent; the block leaves an existing role untouched. Set a password
only for a newly created role, using `\password` at the psql prompt (it does
not echo the password). Never put passwords in SQL or on a command line.

```sql
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'business_ai_runtime') THEN
        CREATE ROLE business_ai_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
            NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;
-- Only if the role was just created:
\password business_ai_runtime
```

```sql
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'business_ai_migrator') THEN
        CREATE ROLE business_ai_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
            NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;
-- Only if the role was just created:
\password business_ai_migrator
```

Give both roles database `CONNECT`, but not database `CREATE`. The migration
role needs `USAGE, CREATE` on the `public` schema; the runtime role needs only
`USAGE`. These commands modify database privileges:

```sql
SELECT format(
    'GRANT CONNECT ON DATABASE %I TO business_ai_runtime, business_ai_migrator',
    current_database()
) \gexec
SELECT format(
    'REVOKE CREATE ON DATABASE %I FROM business_ai_runtime, business_ai_migrator',
    current_database()
) \gexec

GRANT USAGE, CREATE ON SCHEMA public TO business_ai_migrator;
GRANT USAGE ON SCHEMA public TO business_ai_runtime;
REVOKE CREATE ON SCHEMA public FROM business_ai_runtime;

-- Remove any old default grants to runtime, globally and in public.
ALTER DEFAULT PRIVILEGES FOR ROLE business_ai_migrator
    REVOKE ALL ON TABLES FROM business_ai_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE business_ai_migrator IN SCHEMA public
    REVOKE ALL ON TABLES FROM business_ai_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE business_ai_migrator
    REVOKE USAGE ON TYPES FROM business_ai_runtime;
ALTER DEFAULT PRIVILEGES FOR ROLE business_ai_migrator IN SCHEMA public
    REVOKE USAGE ON TYPES FROM business_ai_runtime;
```

For an existing schema, transfer ownership of these objects to the migration
role so future Alembic migrations can modify them, not only create new
objects. Run the following only after confirming that all six objects exist in
`public`, reviewing each current owner, confirming `business_ai_migrator`
exists, and confirming the connected admin has sufficient authority to change
each owner. A non-superuser admin must own each object and be able to `SET ROLE`
to `business_ai_migrator`; the migration role must have `CREATE` on `public`.
If any object is missing or is outside `public`, stop; do not run the whole
block. On a fresh database with no application objects yet, skip this block;
Alembic will create them as `business_ai_migrator`.

```sql
ALTER TABLE public.organizations OWNER TO business_ai_migrator;
ALTER TABLE public.users OWNER TO business_ai_migrator;
ALTER TABLE public.organization_members OWNER TO business_ai_migrator;
ALTER TABLE public.invitations OWNER TO business_ai_migrator;
ALTER TABLE public.alembic_version OWNER TO business_ai_migrator;
ALTER TYPE public.membership_role OWNER TO business_ai_migrator;
```

Add these values to the local, ignored `.env` after setting the role passwords
privately:

```dotenv
POSTGRES_RUNTIME_USER=business_ai_runtime
POSTGRES_RUNTIME_PASSWORD=<runtime password>
POSTGRES_MIGRATION_USER=business_ai_migrator
POSTGRES_MIGRATION_PASSWORD=<migration password>
```

Before running Alembic, check whether pgvector is already installed:

```sql
SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
```

If a row is returned, leave the extension owner unchanged. If it is absent,
the extension may need to be installed by the existing database administrator
before running Alembic as `business_ai_migrator`. Do not grant `SUPERUSER` or
database ownership to the migration role. Once the extension is available,
run `alembic upgrade head`. The migration role owns objects it creates.

After Alembic, grant runtime only the current application-table and enum
privileges, and keep the Alembic version table inaccessible:

```sql
GRANT SELECT, INSERT, UPDATE, DELETE
    ON TABLE public.organizations, public.users,
        public.organization_members, public.invitations
    TO business_ai_runtime;
GRANT USAGE ON TYPE public.membership_role TO business_ai_runtime;
REVOKE ALL PRIVILEGES ON TABLE public.alembic_version
    FROM business_ai_runtime, PUBLIC;
```

Do not grant runtime access through default privileges. Inspect existing
database, schema, table, and default ACLs, as well as `PUBLIC` privileges and
role memberships; remove unintended access deliberately. The psql read-only
commands `\l+`, `\dn+ public`, `\dp public.*`, and `\ddp` help review these
ACLs. Do not change ownership of the database or pgvector extension. On an
existing database, stop if an object is missing, in an unexpected schema, or
owned by an unexpected role; do not broaden privileges to work around it.

After `alembic upgrade head`, verify effective privileges as the admin. These
checks include grants obtained through `PUBLIC` or memberships:

```sql
SELECT
    has_database_privilege('business_ai_runtime', current_database(), 'CONNECT')
        AS runtime_connect,
    has_database_privilege('business_ai_runtime', current_database(), 'CREATE')
        AS runtime_create,
    has_database_privilege('business_ai_migrator', current_database(), 'CONNECT')
        AS migrator_connect,
    has_database_privilege('business_ai_migrator', current_database(), 'CREATE')
        AS migrator_create;

SELECT
    has_schema_privilege('business_ai_runtime', 'public', 'USAGE')
        AS runtime_schema_usage,
    has_schema_privilege('business_ai_runtime', 'public', 'CREATE')
        AS runtime_schema_create,
    has_schema_privilege('business_ai_migrator', 'public', 'USAGE')
        AS migrator_schema_usage,
    has_schema_privilege('business_ai_migrator', 'public', 'CREATE')
        AS migrator_schema_create;

SELECT table_name,
       has_table_privilege('business_ai_runtime', format('public.%I', table_name), 'SELECT') AS can_select,
       has_table_privilege('business_ai_runtime', format('public.%I', table_name), 'INSERT') AS can_insert,
       has_table_privilege('business_ai_runtime', format('public.%I', table_name), 'UPDATE') AS can_update,
       has_table_privilege('business_ai_runtime', format('public.%I', table_name), 'DELETE') AS can_delete,
       has_table_privilege('business_ai_runtime', format('public.%I', table_name), 'TRUNCATE') AS can_truncate,
       has_table_privilege('business_ai_runtime', format('public.%I', table_name), 'REFERENCES') AS can_reference,
       has_table_privilege('business_ai_runtime', format('public.%I', table_name), 'TRIGGER') AS can_trigger
FROM (VALUES ('organizations'), ('users'), ('organization_members'), ('invitations'))
     AS app_tables(table_name);

SELECT
    has_table_privilege('business_ai_runtime', 'public.alembic_version', 'SELECT')
        AS can_select,
    has_table_privilege('business_ai_runtime', 'public.alembic_version', 'INSERT')
        AS can_insert,
    has_table_privilege('business_ai_runtime', 'public.alembic_version', 'UPDATE')
        AS can_update,
    has_table_privilege('business_ai_runtime', 'public.alembic_version', 'DELETE')
        AS can_delete,
    has_table_privilege('business_ai_runtime', 'public.alembic_version', 'TRUNCATE')
        AS can_truncate,
    has_table_privilege('business_ai_runtime', 'public.alembic_version', 'REFERENCES')
        AS can_reference,
    has_table_privilege('business_ai_runtime', 'public.alembic_version', 'TRIGGER')
        AS can_trigger;

SELECT c.relname, pg_get_userbyid(c.relowner) AS owner,
       pg_get_userbyid(c.relowner) <> 'business_ai_runtime' AS not_runtime_owner
FROM pg_class AS c
JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN (
      'organizations', 'users', 'organization_members', 'invitations',
      'alembic_version'
  );

SELECT has_type_privilege(
    'business_ai_runtime', 'public.membership_role', 'USAGE'
) AS runtime_enum_usage,
       pg_get_userbyid(t.typowner) <> 'business_ai_runtime' AS not_runtime_owner
FROM pg_type AS t
JOIN pg_namespace AS n ON n.oid = t.typnamespace
WHERE n.nspname = 'public' AND t.typname = 'membership_role';
```

Expected: runtime has `CONNECT`, schema `USAGE`, and CRUD on each of the four
application tables, but not `TRUNCATE`, `REFERENCES`, or `TRIGGER`; it has no
database/schema `CREATE`, no privilege on `alembic_version`, and does not own
application tables, `alembic_version`, or `membership_role`. The migration
role owns the five tables and `membership_role`; it has database `CONNECT`
but not `CREATE`, and schema `USAGE, CREATE`. Review the membership and ACL
output above for unintended `PUBLIC` or inherited privileges; stop if any
effective result differs. FastAPI uses the runtime credentials; Alembic uses
the migration credentials. Start FastAPI only after these checks pass.

The API is available at `http://127.0.0.1:8000`. Interactive API documentation
is at `/docs`.

## Health checks

- `GET /health/live` confirms the application process is serving requests.
- `GET /health/ready` runs `SELECT 1` against PostgreSQL and returns HTTP 503 if
  the database is unavailable.

## Migrations

Run `alembic upgrade head` to enable the PostgreSQL `vector` extension. The
migration uses `IF NOT EXISTS` and does not drop the extension on downgrade,
since it may already be in use elsewhere in the database.

The initial schema migration creates:

- `organizations`, with a unique slug.
- `users`, with a normalized, unique email and password hash.
- `organization_members`, linking users to organizations with `owner`, `admin`,
  or `member` roles and a unique organization/user pair.
- `invitations`, storing an invitation token hash (never the plaintext token),
  its role, expiry, and optional acceptance timestamp.

Entity identifiers are UUIDs; timestamps are timezone-aware. Organization and
user deletions cascade to their memberships, and organization deletions cascade
to invitations. Tenant RLS policies and authentication endpoints are not part
of this schema.

Invitation creation goes through `app.services.invitations.build_invitation`.
It returns the generated one-time plaintext token for delivery and an invitation
record containing only its SHA-256 hash. Persist the returned invitation; do
not persist or log the returned plaintext token. The hash has a database
uniqueness constraint.

When adding ORM models, import them from `app/models/__init__.py` so Alembic's
metadata includes them. Generate a revision with
`alembic revision --autogenerate -m "describe schema change"`.

## Tests

```powershell
python -m pytest
```

SQLite-backed unit tests run without PostgreSQL. PostgreSQL integration tests
use a temporary schema inside a rolled-back transaction and are skipped unless
`TEST_DATABASE_URL` is set. Provision a separate `business_ai_test` database
owned by a dedicated `business_ai_test_owner` role; do not give database
`CREATE` to `business_ai_migrator` for the fixture. As with the application
roles, inspect an existing test-owner role before proceeding, create it only
if missing, and do not reset its password. Connect as the existing bootstrap
admin and inspect the role and its memberships first:

```sql
SELECT rolname, rolcanlogin, rolsuper, rolinherit, rolcreatedb,
       rolcreaterole, rolreplication, rolbypassrls
FROM pg_roles
WHERE rolname = 'business_ai_test_owner';

SELECT pg_get_userbyid(member) AS member,
       pg_get_userbyid(roleid) AS granted_role,
       admin_option, inherit_option, set_option
FROM pg_auth_members
WHERE member = (
    SELECT oid FROM pg_roles WHERE rolname = 'business_ai_test_owner'
);
```

If the role is missing, create it and set its password with `\password`:

```sql
CREATE ROLE business_ai_test_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;
\password business_ai_test_owner
```

Only run the `CREATE ROLE` statement if the role does not already exist. Check
that `business_ai_test` does not already exist before creating it; never drop
or recreate an existing database:

```sql
CREATE DATABASE business_ai_test OWNER business_ai_test_owner;
GRANT CONNECT ON DATABASE business_ai_test TO business_ai_runtime;
```

These are test-environment database changes. The test owner owns only this
dedicated test database and can create the temporary schema used by the
fixture. Before role-security integration tests, provision the application
tables, `alembic_version`, and `membership_role` in this test database and
apply the intended runtime grants there. `test_database_roles.py` connects
only to `business_ai_test` through `TEST_RUNTIME_DATABASE_URL` and checks the
runtime role's effective privileges. It does not create or alter database
objects or permissions. It skips if that URL is not set and rejects a URL
using another database or role.

Run the integration tests from PowerShell. Both dedicated database passwords
are entered as secure prompts; the URLs are held in variables, not printed,
and removed from process environment after tests. This script does not read
credentials from `.env`:

```powershell
$testExitCode = 1
$testOwnerPasswordSecure = $null
$runtimePasswordSecure = $null
$testOwnerPasswordPointer = [IntPtr]::Zero
$runtimePasswordPointer = [IntPtr]::Zero
try {
    $testOwnerPasswordSecure = Read-Host "Test-owner password" -AsSecureString
    $runtimePasswordSecure = Read-Host "Runtime-role password" -AsSecureString
    $testOwnerPasswordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($testOwnerPasswordSecure)
    $runtimePasswordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($runtimePasswordSecure)
    $testOwnerPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($testOwnerPasswordPointer)
    $runtimePassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($runtimePasswordPointer)
    $port = Read-Host "PostgreSQL port [5432]"
    if ([string]::IsNullOrWhiteSpace($port)) { $port = "5432" }
    if ($port -notmatch '^\d+$') { throw "PostgreSQL port must be numeric" }
    $testDatabaseUrl = "postgresql+asyncpg://business_ai_test_owner:{0}@127.0.0.1:{1}/business_ai_test" -f `
        [Uri]::EscapeDataString($testOwnerPassword), $port
    $runtimeUrl = "postgresql+asyncpg://business_ai_runtime:{0}@127.0.0.1:{1}/business_ai_test" -f `
        [Uri]::EscapeDataString($runtimePassword), $port
    $env:TEST_DATABASE_URL = $testDatabaseUrl
    $env:TEST_RUNTIME_DATABASE_URL = $runtimeUrl
    .\.venv\Scripts\python.exe -m pytest -q -m integration
    $testExitCode = $LASTEXITCODE
}
finally {
    Remove-Item Env:TEST_DATABASE_URL, Env:TEST_RUNTIME_DATABASE_URL -ErrorAction SilentlyContinue
    if ($testOwnerPasswordPointer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($testOwnerPasswordPointer)
    }
    if ($runtimePasswordPointer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($runtimePasswordPointer)
    }
    if ($testOwnerPasswordSecure) { $testOwnerPasswordSecure.Dispose() }
    if ($runtimePasswordSecure) { $runtimePasswordSecure.Dispose() }
    Remove-Variable testOwnerPassword, runtimePassword, testDatabaseUrl, runtimeUrl,
        port, testOwnerPasswordSecure, runtimePasswordSecure,
        testOwnerPasswordPointer, runtimePasswordPointer -ErrorAction SilentlyContinue
}
if ($testExitCode -ne 0) { exit $testExitCode }
```

The schema fixture creates a unique schema inside a transaction and rolls it
back. It does not drop, truncate, or recreate the database or application
tables.

## Project layout

```text
app/
  api/          HTTP routes
  core/         Settings and logging
  db/           SQLAlchemy base, engine, and session
  models/       ORM models
  schemas/      Pydantic schemas
  services/     Application services
  repositories/ Data access
migrations/     Alembic environment and revisions
tests/          Pytest suite
```
