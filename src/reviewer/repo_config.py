"""Per-repository review configuration (`.github/ai-review.yml`).

Lets a repo customize the reviewer without changing the workflow: path filters,
a severity threshold, free-form review instructions, and a max-files cap. The file
is read from the PR's BASE ref (the target branch), so a pull request cannot weaken
the review of itself.

Example `.github/ai-review.yml`:

    min_severity: major
    max_files: 40
    instructions: |
      This is a payments service. Pay extra attention to money rounding,
      idempotency keys, and PII in logs.
    path_filters:
      - "src/**/*.py"
      - "!**/migrations/**"
"""

from __future__ import annotations

import yaml
from pydantic import BaseModel, field_validator

from .logging_config import get_logger

log = get_logger(__name__)

REPO_CONFIG_PATH = ".github/ai-review.yml"


class RepoConfig(BaseModel):
    """Optional per-repo overrides; all fields default to "unset"."""

    path_filters: list[str] | None = None
    min_severity: str | None = None
    instructions: str = ""
    max_files: int | None = None
    review_drafts: bool | None = None

    model_config = {"extra": "ignore"}

    @field_validator("min_severity")
    @classmethod
    def _validate_min_severity(cls, v: str | None) -> str | None:
        if v is None:
            return None
        allowed = {"critical", "major", "minor", "suggestion"}
        if v not in allowed:
            raise ValueError(f"min_severity must be one of {sorted(allowed)}")
        return v


def load_repo_config(text: str | None) -> RepoConfig:
    """Parse `.github/ai-review.yml` contents. Returns defaults on missing/invalid."""
    if not text or not text.strip():
        return RepoConfig()
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        log.warning("repo_config_parse_failed", error=str(exc))
        return RepoConfig()
    if not isinstance(data, dict):
        log.warning("repo_config_not_a_mapping")
        return RepoConfig()
    try:
        return RepoConfig.model_validate(data)
    except ValueError as exc:
        log.warning("repo_config_invalid", error=str(exc))
        return RepoConfig()
