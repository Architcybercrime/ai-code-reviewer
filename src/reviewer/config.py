"""Centralized, validated configuration.

Settings are loaded (in order of precedence) from:
1. Explicit constructor arguments,
2. Environment variables (prefixed with ``REVIEWER_`` where noted),
3. A local ``.env`` file,
4. The defaults defined here.

Keeping configuration in one validated place is the "config management" stage of
the lifecycle: every run is reproducible from its environment.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Default path-filter rules. Inclusion rules (no ``!``) restrict review to matches;
# exclusion rules (``!``) drop matches. Mirrors the reference action's defaults but
# trimmed to the noise that genuinely should never be reviewed.
DEFAULT_PATH_FILTERS: list[str] = [
    "!**/*.lock",
    "!**/*.min.js",
    "!**/*.min.css",
    "!**/*.map",
    "!**/*.svg",
    "!**/*.png",
    "!**/*.jpg",
    "!**/*.jpeg",
    "!**/*.gif",
    "!**/*.ico",
    "!**/*.pdf",
    "!**/dist/**",
    "!**/build/**",
    "!**/vendor/**",
    "!**/node_modules/**",
    "!**/__pycache__/**",
    "!**/*.pb.go",
    "!**/gen/**",
    "!**/_gen/**",
]


class Settings(BaseSettings):
    """Validated application settings."""

    model_config = SettingsConfigDict(
        env_prefix="REVIEWER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Secrets (no REVIEWER_ prefix; these use their conventional names) ---
    anthropic_api_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="ANTHROPIC_API_KEY"
    )
    github_token: SecretStr = Field(default=SecretStr(""), validation_alias="GITHUB_TOKEN")
    github_webhook_secret: SecretStr = Field(
        default=SecretStr(""), validation_alias="GITHUB_WEBHOOK_SECRET"
    )

    # --- Model configuration ---
    # Primary review model. Opus 4.7 rejects sampling params (temperature/top_p) and
    # budget_tokens; thinking depth is controlled via `effort` + adaptive thinking.
    model: str = "claude-opus-4-7"
    # Cheaper model for PR-level summary aggregation.
    summary_model: str = "claude-haiku-4-5"
    # Effort for the review model (low|medium|high|max). Only applied to models that
    # support it (Opus 4.5+/Sonnet 4.6); ignored otherwise.
    effort: str = "high"
    # Enable adaptive thinking on the review model for deeper bug-finding.
    enable_thinking: bool = True
    max_output_tokens: int = 8192

    # --- Review behavior ---
    max_files: int = 60
    max_diff_tokens_per_file: int = 12_000
    concurrency: int = 4
    post_lgtm: bool = False
    path_filters: list[str] = Field(default_factory=lambda: list(DEFAULT_PATH_FILTERS))
    # Only post findings at or above this severity ("" = no threshold).
    # One of: "", critical, major, minor, suggestion.
    min_severity: str = ""
    # Whether to review PRs still in the draft state.
    review_drafts: bool = False
    # Read per-repo overrides from .github/ai-review.yml (off the base ref).
    use_repo_config: bool = True
    # Mention token that triggers a conversational reply on a review comment.
    bot_mention: str = "@ai-reviewer"
    # Post a GitHub Check Run with findings as annotations (needs checks: write).
    post_check_run: bool = False
    check_run_name: str = "AI Code Review"

    # --- API resilience ---
    api_retries: int = 4
    api_timeout_seconds: float = 120.0

    # --- Webhook job queue (optional) ---
    # If set, the webhook server enqueues reviews to Redis/RQ (durable across
    # restarts, processed by `ai-review-worker`). If empty, reviews run in-process
    # via FastAPI background tasks.
    redis_url: str = ""
    queue_name: str = "reviews"

    # When no GITHUB_WEBHOOK_SECRET is set, the webhook rejects all requests by
    # default (secure). Set this to true ONLY for local development to accept
    # unsigned deliveries.
    allow_insecure_webhook: bool = False

    # --- Logging ---
    log_level: str = "INFO"
    log_json: bool = True

    @field_validator("effort")
    @classmethod
    def _validate_effort(cls, v: str) -> str:
        allowed = {"low", "medium", "high", "max"}
        if v not in allowed:
            raise ValueError(f"effort must be one of {sorted(allowed)}")
        return v

    @field_validator("min_severity")
    @classmethod
    def _validate_min_severity(cls, v: str) -> str:
        allowed = {"", "critical", "major", "minor", "suggestion"}
        if v not in allowed:
            raise ValueError(f"min_severity must be one of {sorted(allowed)}")
        return v

    @field_validator("concurrency", "api_retries")
    @classmethod
    def _validate_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("must be >= 1")
        return v

    def require_anthropic_key(self) -> str:
        """Return the Anthropic key or raise a clear error if unset."""
        key = self.anthropic_api_key.get_secret_value()
        if not key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Provide it via environment or .env file."
            )
        return key

    def require_github_token(self) -> str:
        """Return the GitHub token or raise a clear error if unset."""
        token = self.github_token.get_secret_value()
        if not token:
            raise RuntimeError(
                "GITHUB_TOKEN is not set. Provide it via environment or .env file."
            )
        return token


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance (singleton for the process)."""
    return Settings()
