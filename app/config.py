"""Settings, all from environment variables (or a local .env file). No secrets in the code."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = "postgresql://schoolsync:schoolsync@localhost:5432/schoolsync"
    test_database_url: str = "postgresql://schoolsync:schoolsync@localhost:5432/schoolsync_test"
    tenants_file: Path = ROOT / "seed" / "tenants.json"
    log_level: str = "INFO"
    build_workers: int = 2
    db_pool_size: int = 10

    def api_keys(self) -> dict[str, str]:
        """API key -> tenant (school group)."""
        return json.loads(Path(self.tenants_file).read_text(encoding="utf-8"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
