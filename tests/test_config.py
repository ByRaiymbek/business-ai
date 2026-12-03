from app.core.config import MigrationSettings, Settings


def test_runtime_and_migration_urls_use_separate_credentials() -> None:
    runtime = Settings(
        _env_file=None,
        postgres_runtime_user="application_runtime",
        postgres_runtime_password="runtime-secret",
        postgres_db="business_ai",
        postgres_host="127.0.0.1",
        postgres_port=55432,
    )
    migration = MigrationSettings(
        _env_file=None,
        postgres_migration_user="application_migrator",
        postgres_migration_password="migration-secret",
        postgres_db="business_ai",
        postgres_host="127.0.0.1",
        postgres_port=55432,
    )

    runtime_url = runtime.runtime_database_url
    migration_url = migration.migration_database_url

    assert runtime_url.username == "application_runtime"
    assert migration_url.username == "application_migrator"
    assert runtime_url.password == "runtime-secret"
    assert migration_url.password == "migration-secret"
    assert runtime_url.database == migration_url.database == "business_ai"
    assert "runtime-secret" not in repr(runtime_url)
    assert "migration-secret" not in repr(migration_url)
