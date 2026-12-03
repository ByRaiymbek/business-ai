from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class _DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    postgres_db: str
    postgres_host: str = "localhost"
    postgres_port: int = 5432


class Settings(_DatabaseSettings):
    postgres_runtime_user: str
    postgres_runtime_password: SecretStr
    log_level: str = "INFO"

    @property
    def runtime_database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.postgres_runtime_user,
            password=self.postgres_runtime_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


class MigrationSettings(_DatabaseSettings):
    postgres_migration_user: str
    postgres_migration_password: SecretStr

    @property
    def migration_database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.postgres_migration_user,
            password=self.postgres_migration_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_migration_settings() -> MigrationSettings:
    return MigrationSettings()
