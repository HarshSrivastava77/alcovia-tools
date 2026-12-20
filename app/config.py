from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")
    host: str = "127.0.0.1"
    port: int = 8000
    action_log: Path = ROOT / "actions_log.jsonl"
