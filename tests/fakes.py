"""Reusable test doubles for Anthropic and the LLM provider (no network)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from reviewer.schemas import FileReview, ParsedFile, PullRequestContext, TokenUsage


@dataclass
class FakeBlock:
    type: str
    text: str = ""


@dataclass
class FakeUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


@dataclass
class FakeResponse:
    content: list[FakeBlock]
    stop_reason: str = "end_turn"
    usage: FakeUsage = field(default_factory=FakeUsage)


class FakeMessages:
    """Records calls and returns queued responses."""

    def __init__(self, responses: list[FakeResponse]) -> None:
        self._responses = responses
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> FakeResponse:
        self.calls.append(kwargs)
        return self._responses.pop(0)


class FakeAnthropic:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.messages = FakeMessages(responses)


def make_json_response(payload: str, **usage: int) -> FakeResponse:
    return FakeResponse(content=[FakeBlock(type="text", text=payload)], usage=FakeUsage(**usage))


class FakeLLM:
    """A deterministic LLMProvider for pipeline tests."""

    def __init__(
        self, reviews: dict[str, FileReview] | None = None, summary: str = "All good."
    ) -> None:
        self._reviews = reviews or {}
        self._summary = summary
        self.reviewed: list[str] = []

    def review_file(
        self, pr: PullRequestContext, parsed: ParsedFile
    ) -> tuple[FileReview, TokenUsage]:
        self.reviewed.append(parsed.filename)
        review = self._reviews.get(parsed.filename, FileReview(filename=parsed.filename))
        return review, TokenUsage(input_tokens=10, output_tokens=5)

    def summarize_review(self, title: str, body: str) -> tuple[str, TokenUsage]:
        return self._summary, TokenUsage(input_tokens=3, output_tokens=2)
