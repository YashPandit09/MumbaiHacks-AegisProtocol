"""Central application configuration using pydantic-settings.

All settings are read from environment variables (and optionally a `.env`
file). Secrets are stored as pydantic `SecretStr` and must be read with
`.get_secret_value()` only at the point of use. Never log secret values —
use `safe_summary()` for presence-only logging.
"""

import re
from functools import lru_cache
from typing import List, Optional
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings


def _is_placeholder(value: Optional[str]) -> bool:
    """Return True if a secret value is empty or an obvious placeholder."""
    if not value:
        return True
    v = value.strip().strip('"').strip("'").lower()
    if not v:
        return True
    if v.startswith("your-") or v.startswith("changeme"):
        return True
    # Very short values (less than 8 chars) are likely placeholders
    if len(v) < 8:
        return True
    return False


class Settings(BaseSettings):
    """Application settings."""

    # ------------------------------------------------------------------
    # LLM (Google Gemini)
    # ------------------------------------------------------------------
    GEMINI_API_KEY: Optional[SecretStr] = Field(default=None)
    GEMINI_API_KEY_1: Optional[SecretStr] = Field(default=None)
    GEMINI_API_KEY_2: Optional[SecretStr] = Field(default=None)
    GEMINI_MODEL: str = Field(default="gemini-2.0-flash-lite")

    # ------------------------------------------------------------------
    # Search / scraping (optional integrations)
    # ------------------------------------------------------------------
    APIFY_TOKEN: Optional[SecretStr] = Field(default=None)

    # ------------------------------------------------------------------
    # App security
    # ------------------------------------------------------------------
    ADMIN_API_KEY: Optional[SecretStr] = Field(default=None)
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
    # Supabase (database — handled separately, left untouched)
    # ------------------------------------------------------------------
    SUPABASE_URL: Optional[str] = Field(default=None)
    SUPABASE_SERVICE_ROLE_KEY: Optional[str] = Field(default=None)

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
        """Return deduplicated, non-placeholder Gemini API keys in priority order.

        Priority: GEMINI_API_KEY_2 -> GEMINI_API_KEY_1 -> GEMINI_API_KEY
        """
        keys: List[str] = []
        for key_field in (
            self.GEMINI_API_KEY_2,
            self.GEMINI_API_KEY_1,
            self.GEMINI_API_KEY,
        ):
            if key_field is None:
                continue
            raw = key_field.get_secret_value()
            if _is_placeholder(raw):
                continue
            cleaned = raw.strip().strip('"').strip("'")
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
    def has_apify(self) -> bool:
        return self.APIFY_TOKEN is not None and not _is_placeholder(
            self.APIFY_TOKEN.get_secret_value()
        )

    @property
    def has_admin_key(self) -> bool:
        return self.ADMIN_API_KEY is not None and not _is_placeholder(
            self.ADMIN_API_KEY.get_secret_value()
        )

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
            "apify": "configured" if self.has_apify else "missing",
            "admin_api_key": "configured" if self.has_admin_key else "missing",
            "log_level": self.LOG_LEVEL,
        }


@lru_cache()
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
