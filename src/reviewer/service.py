"""Composition root: build a ready-to-run pipeline from settings.

Keeping wiring in one place means the CLI, the GitHub Action entrypoint, and the
FastAPI webhook server all construct the pipeline identically.
"""

from __future__ import annotations

from .comment_reply import CommentReplyHandler
from .config import Settings, get_settings
from .github_client import GitHubClient
from .llm.claude import ClaudeProvider
from .logging_config import configure_logging
from .pipeline import ReviewPipeline


def build_pipeline(settings: Settings | None = None) -> ReviewPipeline:
    """Construct a ReviewPipeline with the Claude provider and GitHub client."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    github = GitHubClient(token=settings.require_github_token())
    llm = ClaudeProvider(settings)
    return ReviewPipeline(settings, github, llm)


def build_comment_handler(settings: Settings | None = None) -> CommentReplyHandler:
    """Construct a CommentReplyHandler with the Claude provider and GitHub client."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)
    github = GitHubClient(token=settings.require_github_token())
    llm = ClaudeProvider(settings)
    return CommentReplyHandler(settings, github, llm)
