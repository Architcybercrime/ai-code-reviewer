"""The LLM provider interface.

Abstracting the model behind a Protocol keeps the pipeline provider-agnostic: the
Claude implementation lives in ``claude.py``, and a fake implementation in the test
suite lets the rest of the pipeline be tested without network calls.
"""

from __future__ import annotations

from typing import Protocol

from ..schemas import FileReview, ParsedFile, PullRequestContext, TokenUsage


class LLMProvider(Protocol):
    """A code-review language model."""

    def review_file(
        self, pr: PullRequestContext, parsed: ParsedFile
    ) -> tuple[FileReview, TokenUsage]:
        """Review a single file's diff and return structured findings + token usage."""
        ...

    def summarize_review(
        self, title: str, body: str
    ) -> tuple[str, TokenUsage]:
        """Produce a PR-level Markdown summary from per-file summaries/findings."""
        ...

    def answer_comment(
        self, filename: str, diff_hunk: str, conversation: str
    ) -> tuple[str, TokenUsage]:
        """Answer a developer's reply within a review-comment thread."""
        ...
