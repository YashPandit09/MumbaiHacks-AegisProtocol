"""Central application configuration using pydantic-settings.

All settings are read from environment variables (and optionally a `.env`
file). Secrets are never logged — use `safe_summary()` for presence-only
logging.
"""

from functools import lru_cache
from typing import List, Optional
from pydantic import Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application settings."""

    # ------------------------------------------------------------------
    # Gemini AI
    # ------------------------------------------------------------------
    GEMINI_API_KEY: Optional[str] = Field(default=None)
    GEMINI_API_KEY_1: Optional[str] = Field(default=None)
    GEMINI_API_KEY_2: Optional[str] = Field(default=None)
    GEMINI_MODEL: str = Field(default="gemini-2.0-flash-lite")

    # ------------------------------------------------------------------
    # Supabase
    # ------------------------------------------------------------------
    SUPABASE_URL: Optional[str] = Field(default=None)
    SUPABASE_SERVICE_ROLE_KEY: Optional[str] = Field(default=None)

    # ------------------------------------------------------------------
    # Yahoo Finance (Scout Agent)
    # ------------------------------------------------------------------
    YF_API_KEY: Optional[str] = Field(default=None)

    # ------------------------------------------------------------------
    # Apify (Trending Agent / Personal Watch)
    # ------------------------------------------------------------------
    APIFY_TOKEN: Optional[str] = Field(default=None)

    # ------------------------------------------------------------------
    # CORS
    # ------------------------------------------------------------------
    ALLOWED_ORIGINS: str = Field(default="http://localhost:8000")

    # ------------------------------------------------------------------
    # Environment / mode
    # ------------------------------------------------------------------
    ENVIRONMENT: str = Field(default="development")
    DEMO_MODE: bool = Field(default=False)

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------
    LOG_LEVEL: str = Field(default="INFO")

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------
    DASHBOARD_TTL: int = Field(default=300)
    DASHBOARD_SCAN_LIMIT: int = Field(default=20000)

    # ------------------------------------------------------------------
    # Twilio (Personal Watch alerts)
    # ------------------------------------------------------------------
    TWILIO_ACCOUNT_SID: Optional[str] = Field(default=None)
    TWILIO_AUTH_TOKEN: Optional[str] = Field(default=None)
    TWILIO_PHONE_NUMBER: Optional[str] = Field(default=None)

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": True,
        "extra": "ignore",
    }

    # ------------------------------------------------------------------
    # Derived helpers
    # ------------------------------------------------------------------

    @property
    def gemini_keys(self) -> List[str]:
        """Return deduplicated, non-empty Gemini API keys in priority order."""
        keys: List[str] = []
        for key in (self.GEMINI_API_KEY_2, self.GEMINI_API_KEY_1, self.GEMINI_API_KEY):
            if key and key.strip():
                cleaned = key.strip().strip('"').strip("'")
                if cleaned and cleaned not in keys:
                    keys.append(cleaned)
        return keys

    @property
    def has_gemini(self) -> bool:
        return len(self.gemini_keys) > 0

    @property
    def has_supabase(self) -> bool:
        return bool(self.SUPABASE_URL and self.SUPABASE_SERVICE_ROLE_KEY)

    @property
    def has_yf(self) -> bool:
        return bool(self.YF_API_KEY and self.YF_API_KEY.strip())

    @property
    def has_apify(self) -> bool:
        return bool(self.APIFY_TOKEN and self.APIFY_TOKEN.strip())

    @property
    def allowed_origins_list(self) -> List[str]:
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

    def safe_summary(self) -> dict:
        """Return presence-only configuration summary (no secret values)."""
        return {
            "environment": self.ENVIRONMENT,
            "demo_mode": self.DEMO_MODE,
            "gemini": "configured" if self.has_gemini else "missing",
            "gemini_model": self.GEMINI_MODEL if self.has_gemini else None,
            "supabase": "configured" if self.has_supabase else "missing",
            "yf_api": "configured" if self.has_yf else "missing",
            "apify": "configured" if self.has_apify else "missing",
            "log_level": self.LOG_LEVEL,
        }


@lru_cache()
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
