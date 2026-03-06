from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Enviagora Etiquetas"
    environment: str = "production"
    debug: bool = False
    secret_key: str = "change-me-in-production"
    access_token_expire_minutes: int = 60 * 12
    database_url: str = "sqlite:///./app.db"
    redis_url: str = "redis://redis:6379/0"
    upload_dir: str = "/data/uploads"
    export_dir: str = "/data/exports"
    max_upload_files: int = 5000
    max_upload_size_mb: int = 250
    api_prefix: str = "/api/v1"
    default_admin_username: str = "admin"
    default_admin_password: str = "admin123"
    allowed_origins: str = "*"
    workers_hint: int = 6
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    @property
    def allowed_origins_list(self) -> list[str]:
        return [x.strip() for x in self.allowed_origins.split(",") if x.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
