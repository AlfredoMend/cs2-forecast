"""Runtime configuration. Every value can be overridden by an environment variable (see .env.example)."""
from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(ROOT / ".env"), env_prefix="CS2_", extra="ignore")

    data_dir: Path = ROOT / "data"
    database_url: str = ""  # empty -> SQLite file in data_dir

    # Sources
    pandascore_token: str = ""
    polymarket_enabled: bool = True
    user_agent: str = "cs2-match-predictor/1.0"
    http_timeout: float = 45.0
    http_retries: int = 4

    # Schedules
    refresh_minutes: int = 20
    history_refresh_hours: int = 12
    retrain_days: int = 7

    # Slate
    lookahead_hours: int = 168

    # Prediction policy
    min_team_matches: int = 5  # fewer rated matches than this for either side -> no prediction
    stale_days: int = 60  # team inactive for longer -> no prediction

    # API
    cors_origins: str = "*"
    run_scheduler: bool = False  # run the update loop inside the API process
    admin_token: str = ""  # required by POST /api/v1/admin/*; those routes are off when empty

    @property
    def db_url(self) -> str:
        if self.database_url:
            url = self.database_url
            for prefix in ("postgres://", "postgresql://"):
                if url.startswith(prefix):
                    return "postgresql+psycopg://" + url[len(prefix):]
            return url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{self.data_dir / 'cs2.sqlite'}"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def model_dir(self) -> Path:
        return self.data_dir / "models"


settings = Settings()
