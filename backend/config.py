"""Central application configuration using pydantic-settings.

All settings are read from environment variables (and optionally a `.env`
file). Secrets are stored as pydantic `SecretStr` and must be read with
`.get_secret_value()` only at the point of use. Never log secret values —
use `safe_summary()` for presence-only logging.
"""

import logging
from contextvars import ContextVar
from functools import lru_cache
from typing import List, Literal, Optional
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Request-id context (propagated to every log line during a request)
# ---------------------------------------------------------------------------

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


def get_request_id() -> str:
    """Return the current request id, or "-" when outside a request."""
    return request_id_var.get("-")


def set_request_id(rid: str) -> None:
    """Set the current request id (called by request middleware)."""
    request_id_var.set(rid)


def reset_request_id() -> None:
    """Reset the current request id (called after a request finishes)."""
    request_id_var.set("-")


class RequestIdFilter(logging.Filter):
    """Logging filter that injects the current request id into each record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


def _is_placeholder(value: Optional[str]) -> bool:
    """Return True if a secret/URL value is empty or an obvious placeholder.

    Recognizes: empty/whitespace, values starting with "your-" or "changeme",
    values containing "your-project", "replace-me", "xxx", "example.com",
    or values shorter than 8 chars.
    """
    if not value:
        return True
    v = value.strip().strip('"').strip("'").lower()
    if not v:
        return True
    placeholder_markers = (
        "your-",
        "changeme",
        "your-project",
        "replace-me",
        "xxx",
        "example.com",
    )
    if any(marker in v for marker in placeholder_markers):
        return True
    # Very short values (less than 8 chars) are likely placeholders
    if len(v) < 8:
        return True
    return False


class Settings(BaseSettings):
    """Application settings."""

    # ------------------------------------------------------------------
    # LLM (single provider key — Groq, OpenAI-compatible, or any OpenAI-like API)
    # ------------------------------------------------------------------
    LLM_BASE_URL: str = Field(default="https://api.groq.com/openai/v1")
    LLM_API_KEY: Optional[SecretStr] = Field(default=None)
    LLM_MODEL: str = Field(default="openai/gpt-oss-120b")
    LLM_FALLBACK_MODEL: str = Field(default="openai/gpt-oss-20b")
    LLM_JSON_MODE: Literal["json_schema", "json_object"] = Field(default="json_schema")
    LLM_REASONING_EFFORT: Literal["low", "medium", "high", "none"] = Field(default="low")
    LLM_TIMEOUT_SECONDS: float = Field(default=30.0)
    LLM_MAX_RETRIES: int = Field(default=2)
    MAX_CLAIM_CHARS: int = Field(default=2000)

    # ------------------------------------------------------------------
    # Judge variant (L5): "baseline" (default), "structured" (adds
    # key_facts_in_claim/discrepancies before verdict), or
    # "structured_medium" (structured + higher reasoning effort for the judge
    # call only).
    # ------------------------------------------------------------------
    JUDGE_VARIANT: Literal["baseline", "structured", "structured_medium"] = Field(
        default="baseline"
    )
    LLM_JUDGE_REASONING_EFFORT: Literal["low", "medium", "high", "none"] = Field(default="medium")

    # ------------------------------------------------------------------
    # Search providers
    # ------------------------------------------------------------------
    TAVILY_API_KEY: Optional[SecretStr] = Field(default=None)
    SEARCH_PROVIDER: Literal["tavily", "duckduckgo", "none"] = Field(default="tavily")
    SEARCH_MAX_RESULTS: int = Field(default=5)

    # ------------------------------------------------------------------
    # Search quality / source filtering
    # ------------------------------------------------------------------
    SOURCE_DOMAIN_DENYLIST: str = Field(
        default="facebook.com,instagram.com,linkedin.com,x.com,twitter.com,"
        "pinterest.com,quora.com,reddit.com,tiktok.com,youtube.com,"
        "atlas.org,brainly.com,chegg.com"
    )
    # Comma-separated list of trusted news domains for tier-1 classification
    TRUSTED_NEWS_DOMAINS: str = Field(
        default="reuters.com,apnews.com,bbc.com,cnn.com,nytimes.com,"
        "theguardian.com,wsj.com,ft.com,economist.com,"
        "boomlive.in,altnews.in,factly.in,politifact.com,snopes.com,factcheck.org"
    )

    # Judge prompt limits
    MAX_SOURCES_IN_JUDGE: int = Field(default=5)
    SNIPPET_MAX_CHARS: int = Field(default=500)

    # Tavily search depth (default "basic")
    TAVILY_SEARCH_DEPTH: str = Field(default="basic")

    # ------------------------------------------------------------------
    # LLM throughput / rate-limit handling
    # ------------------------------------------------------------------
    LLM_MAX_CONCURRENCY: int = Field(default=2)
    LLM_MAX_WAIT_SECONDS: float = Field(default=30.0)
    LLM_TPM_LIMIT: int = Field(default=0)
    LLM_USER_MAX_WAIT_SECONDS: float = Field(default=8.0)

    # ------------------------------------------------------------------
    # Search / scraping (optional integrations)
    # ------------------------------------------------------------------
    APIFY_TOKEN: Optional[SecretStr] = Field(default=None)
    APIFY_TWITTER_ACTOR: str = Field(default="apidojo/tweet-scraper")

    # ------------------------------------------------------------------
    # App security & rate limits
    # ------------------------------------------------------------------
    ADMIN_API_KEY: Optional[SecretStr] = Field(default=None)
    ALLOWED_ORIGINS: str = Field(default="http://localhost:8000")
    ALLOWED_HOSTS: str = Field(default="localhost,127.0.0.1,testserver")
    ENABLE_DOCS: Optional[bool] = Field(default=None)
    MAX_BODY_BYTES: int = Field(default=65536)
    RATE_LIMIT_DEFAULT: int = Field(default=60)
    RATE_LIMIT_SIDE_EFFECT: int = Field(default=10)
    MAX_CLAIMS_PER_IP_PER_DAY: int = Field(default=20)
    TRUSTED_PROXY_COUNT: int = Field(default=0)
    LLM_DAILY_CALL_BUDGET: int = Field(default=0)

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

    @model_validator(mode="after")
    def _resolve_enable_docs(self) -> "Settings":
        if self.ENABLE_DOCS is None:
            self.ENABLE_DOCS = self.ENVIRONMENT.strip().lower() != "production"
        return self

    @model_validator(mode="after")
    def _warn_if_fallback_equals_primary(self) -> "Settings":
        if (
            self.LLM_FALLBACK_MODEL
            and self.LLM_MODEL
            and self.LLM_FALLBACK_MODEL.strip() == self.LLM_MODEL.strip()
        ):
            logger.warning(
                "LLM_FALLBACK_MODEL (%s) equals LLM_MODEL (%s); fallback will not provide model diversity.",
                self.LLM_FALLBACK_MODEL,
                self.LLM_MODEL,
            )
        return self

    # ------------------------------------------------------------------
    # Derived helpers
    # ------------------------------------------------------------------

    @property
    def has_llm(self) -> bool:
        """True if a non-placeholder LLM API key is configured."""
        return self.LLM_API_KEY is not None and not _is_placeholder(
            self.LLM_API_KEY.get_secret_value()
        )

    @property
    def has_supabase(self) -> bool:
        return bool(
            self.SUPABASE_URL
            and self.SUPABASE_SERVICE_ROLE_KEY
            and not _is_placeholder(self.SUPABASE_URL)
            and not _is_placeholder(self.SUPABASE_SERVICE_ROLE_KEY)
        )

    @property
    def has_tavily(self) -> bool:
        return self.TAVILY_API_KEY is not None and not _is_placeholder(
            self.TAVILY_API_KEY.get_secret_value()
        )

    @property
    def has_apify(self) -> bool:
        return self.APIFY_TOKEN is not None and not _is_placeholder(
            self.APIFY_TOKEN.get_secret_value()
        )

    @property
    def has_twilio(self) -> bool:
        return bool(
            self.TWILIO_ACCOUNT_SID
            and self.TWILIO_AUTH_TOKEN
            and self.TWILIO_PHONE_NUMBER
            and not _is_placeholder(self.TWILIO_ACCOUNT_SID)
            and not _is_placeholder(self.TWILIO_AUTH_TOKEN)
            and not _is_placeholder(self.TWILIO_PHONE_NUMBER)
        )

    @property
    def has_admin_key(self) -> bool:
        return self.ADMIN_API_KEY is not None and not _is_placeholder(
            self.ADMIN_API_KEY.get_secret_value()
        )

    @property
    def effective_search_provider(self) -> str:
        """Return the search provider that will actually be used.

        If SEARCH_PROVIDER=tavily but no Tavily key is configured, fall back
        to duckduckgo automatically.
        """
        if self.SEARCH_PROVIDER == "tavily" and not self.has_tavily:
            return "duckduckgo"
        return self.SEARCH_PROVIDER

    @property
    def allowed_origins_list(self) -> List[str]:
        return [o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()]

    @property
    def allowed_hosts_list(self) -> List[str]:
        return [h.strip() for h in self.ALLOWED_HOSTS.split(",") if h.strip()]

    def safe_summary(self) -> dict:
        """Return presence-only configuration summary (no secret values)."""
        return {
            "environment": self.ENVIRONMENT,
            "demo_mode": self.DEMO_MODE,
            "llm": "configured"
            if self.has_llm
            else ("placeholder" if self.LLM_API_KEY else "missing"),
            "llm_base_url": self.LLM_BASE_URL if self.has_llm else None,
            "llm_model": self.LLM_MODEL if self.has_llm else None,
            "llm_fallback_model": self.LLM_FALLBACK_MODEL if self.has_llm else None,
            "llm_json_mode": self.LLM_JSON_MODE,
            "llm_reasoning_effort": self.LLM_REASONING_EFFORT,
            "search_provider": self.effective_search_provider,
            "search_max_results": self.SEARCH_MAX_RESULTS,
            "tavily": "configured"
            if self.has_tavily
            else ("placeholder" if self.TAVILY_API_KEY else "missing"),
            "supabase": "configured"
            if self.has_supabase
            else (
                "placeholder"
                if (self.SUPABASE_URL or self.SUPABASE_SERVICE_ROLE_KEY)
                else "missing"
            ),
            "apify": "configured"
            if self.has_apify
            else ("placeholder" if self.APIFY_TOKEN else "missing"),
            "twilio": "configured"
            if self.has_twilio
            else (
                "placeholder" if (self.TWILIO_ACCOUNT_SID or self.TWILIO_AUTH_TOKEN) else "missing"
            ),
            "admin_api_key": "configured"
            if self.has_admin_key
            else ("placeholder" if self.ADMIN_API_KEY else "missing"),
            "log_level": self.LOG_LEVEL,
        }


@lru_cache()
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
