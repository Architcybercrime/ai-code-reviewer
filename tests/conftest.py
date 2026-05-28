"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from reviewer.config import Settings
from reviewer.schemas import PullRequestContext


@pytest.fixture
def settings() -> Settings:
    return Settings(
        ANTHROPIC_API_KEY="test-key",
        GITHUB_TOKEN="test-token",
        model="claude-opus-4-7",
        summary_model="claude-haiku-4-5",
    )


@pytest.fixture
def pr_context() -> PullRequestContext:
    return PullRequestContext(
        owner="octocat",
        repo="hello",
        number=7,
        title="Add division helper",
        description="Adds a divide function.",
        base_sha="aaa",
        head_sha="bbb",
    )
