"""Application settings loaded from environment variables."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    # Works both inside repo (apps/api/src/fuelnet/config/settings.py -> parents[5]/data)
    # and in Docker (/app/data).
    docker_data = Path("/app/data")
    if docker_data.exists():
        return docker_data
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "data"
        if candidate.exists() and (parent / "apps").exists():
            return candidate
    return Path("data")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://fuelnet:fuelnet_dev_only@localhost:5433/fuelnet"
    timezone: str = "Asia/Bahrain"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    data_dir: Path = _default_data_dir()
    default_scenario_id: str = "demo-42017"
    snap_max_distance_m: float = 150.0
    road_graph_required: bool = False
    worker_poll_seconds: float = 2.0
    worker_max_attempts: int = 3
    worker_lock_timeout_seconds: int = 120
    worker_backoff_base_seconds: float = 5.0
    log_level: str = "INFO"
    log_json: bool = True
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_timeout_seconds: float = 20.0
    upda_portal_url: str = "https://planning.bh/en/"
    auth_secret_key: str = "fuelnet-dev-change-me-in-prod"
    auth_token_ttl_minutes: int = 480

    @field_validator("data_dir", mode="before")
    @classmethod
    def _coerce_path(cls, value: str | Path) -> Path:
        return Path(value)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
