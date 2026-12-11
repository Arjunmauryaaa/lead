from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = f"sqlite:///{(ROOT / 'leadatlas.db').as_posix()}"

    # Optional providers. Everything works without them (OpenStreetMap + web search are free).
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"
    serpapi_key: str = ""            # adds Google Maps results via SerpAPI
    google_places_api_key: str = ""  # adds Google Places results

    # Who you are, used in the pitch openers.
    agency_name: str = "our agency"

    # Politeness / throughput
    http_timeout: float = 15.0
    enrich_concurrency: int = 8
    user_agent: str = "LeadAtlas/1.0 (business directory research)"

    # Autopilot
    autopilot_autostart: bool = True  # resume after a restart if it was running


@lru_cache
def get_settings() -> Settings:
    return Settings()
