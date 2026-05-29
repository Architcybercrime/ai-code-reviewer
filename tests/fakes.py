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


@dataclass
class FakeTokenCount:
    input_tokens: int = 0


class FakeMessages:
    """Records calls and returns queued responses."""

    def __init__(self, responses: list[FakeResponse], token_count: int = 0) -> None:
        self._responses = responses
        self._token_count = token_count
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> FakeResponse:
        self.calls.append(kwargs)
        return self._responses.pop(0)

    def count_tokens(self, **kwargs: Any) -> FakeTokenCount:
        return FakeTokenCount(input_tokens=self._token_count)


class FakeAnthropic:
    def __init__(self, responses: list[FakeResponse], token_count: int = 0) -> None:
        self.messages = FakeMessages(responses, token_count=token_count)


def make_json_response(payload: str, **usage: int) -> FakeResponse:
    return FakeResponse(content=[FakeBlock(type="text", text=payload)], usage=FakeUsage(**usage))


class FakeLLM:
    """A deterministic LLMProvider for pipeline tests."""

    def __init__(
        self,
        reviews: dict[str, FileReview] | None = None,
        summary: str = "All good.",
        reply: str = "Thanks — here's my take.",
    ) -> None:
        self._reviews = reviews or {}
        self._summary = summary
        self._reply = reply
        self.reviewed: list[str] = []

    def review_file(
        self, pr: PullRequestContext, parsed: ParsedFile
    ) -> tuple[FileReview, TokenUsage]:
        self.reviewed.append(parsed.filename)
        review = self._reviews.get(parsed.filename, FileReview(filename=parsed.filename))
        return review, TokenUsage(input_tokens=10, output_tokens=5)

    def summarize_review(self, title: str, body: str) -> tuple[str, TokenUsage]:
        return self._summary, TokenUsage(input_tokens=3, output_tokens=2)

    def answer_comment(
        self, filename: str, diff_hunk: str, conversation: str
    ) -> tuple[str, TokenUsage]:
        return self._reply, TokenUsage(input_tokens=4, output_tokens=3)
