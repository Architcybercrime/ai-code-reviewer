"""Claude-backed implementation of :class:`LLMProvider`.

Key behaviors:
- One structured request per file (vs. the reference's multi-turn chat chain).
- Structured outputs via ``output_config.format`` so the model returns a schema-valid
  :class:`FileReview` — no fragile ``LGTM`` string matching.
- Adaptive thinking + ``effort`` on capable models for stronger bug-finding.
- Prompt caching on the system prompt so the stable PR context is reused across files.
- Token/cost accounting from ``usage`` (including cache hits) for monitoring.
"""

from __future__ import annotations

from typing import Any

import anthropic
from pydantic import ValidationError

from ..config import Settings
from ..logging_config import get_logger
from ..prompts import (
    build_comment_reply_prompt,
    build_review_system_prompt,
    build_review_user_prompt,
    build_summary_prompt,
)
from ..schemas import FileReview, ParsedFile, PullRequestContext, TokenUsage

log = get_logger(__name__)

# Constraint keywords that the structured-outputs JSON-schema subset does not support.
_UNSUPPORTED_SCHEMA_KEYS = frozenset(
    {
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "pattern",
        "minItems",
        "maxItems",
        "uniqueItems",
        "default",
    }
)


# Upper bound for max_tokens on non-streaming requests (above this the SDK warns
# about HTTP timeouts). We grow the budget up to here when a response is truncated.
_MAX_NONSTREAM_TOKENS = 16_000


def _model_supports_advanced(model: str) -> bool:
    """Whether the model accepts adaptive thinking + the effort parameter."""
    return any(tag in model for tag in ("opus-4-5", "opus-4-6", "opus-4-7", "sonnet-4-6"))


def _sanitize_schema(node: Any) -> Any:
    """Adapt a Pydantic JSON schema to the structured-outputs subset.

    - Drops unsupported validation keywords.
    - On every object, sets ``additionalProperties: false`` and marks all declared
      properties as required (the strict subset requires this; optional fields are
      modeled as nullable in the type itself).
    """
    if isinstance(node, dict):
        cleaned = {k: _sanitize_schema(v) for k, v in node.items() if k not in _UNSUPPORTED_SCHEMA_KEYS}
        if cleaned.get("type") == "object" and "properties" in cleaned:
            cleaned["additionalProperties"] = False
            cleaned["required"] = list(cleaned["properties"].keys())
        return cleaned
    if isinstance(node, list):
        return [_sanitize_schema(item) for item in node]
    return node


def _usage_from_response(usage: Any) -> TokenUsage:
    return TokenUsage(
        input_tokens=getattr(usage, "input_tokens", 0) or 0,
        output_tokens=getattr(usage, "output_tokens", 0) or 0,
        cache_creation_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
    )


class ClaudeProvider:
    """Reviews code with Claude via the Anthropic Messages API."""

    def __init__(self, settings: Settings, client: anthropic.Anthropic | None = None) -> None:
        self._settings = settings
        self._client = client or anthropic.Anthropic(
            api_key=settings.require_anthropic_key(),
            max_retries=settings.api_retries,
            timeout=settings.api_timeout_seconds,
        )
        self._review_schema = _sanitize_schema(FileReview.model_json_schema())

    def review_file(
        self, pr: PullRequestContext, parsed: ParsedFile
    ) -> tuple[FileReview, TokenUsage]:
        system = [
            {
                "type": "text",
                "text": build_review_system_prompt(pr),
                "cache_control": {"type": "ephemeral"},
            }
        ]
        user = build_review_user_prompt(parsed)

        base: dict[str, Any] = {
            "model": self._settings.model,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {
                "format": {"type": "json_schema", "schema": self._review_schema}
            },
        }
        if _model_supports_advanced(self._settings.model):
            base["output_config"]["effort"] = self._settings.effort
            if self._settings.enable_thinking:
                base["thinking"] = {"type": "adaptive"}

        total_usage = TokenUsage()
        max_tokens = self._settings.max_output_tokens

        # If the structured output is truncated by the token cap, the JSON is
        # incomplete and parsing would drop *all* findings for the file. Grow the
        # budget and retry once rather than silently losing the review.
        for attempt in range(2):
            try:
                resp = self._client.messages.create(max_tokens=max_tokens, **base)
            except anthropic.APIError as exc:
                log.error("review_api_error", filename=parsed.filename, error=str(exc))
                return FileReview(filename=parsed.filename), total_usage

            total_usage = total_usage + _usage_from_response(resp.usage)

            if resp.stop_reason == "refusal":
                log.warning("review_refused", filename=parsed.filename)
                return FileReview(filename=parsed.filename), total_usage

            if resp.stop_reason == "max_tokens":
                bigger = min(max_tokens * 2, _MAX_NONSTREAM_TOKENS)
                if attempt == 0 and bigger > max_tokens:
                    log.warning(
                        "review_truncated_retrying",
                        filename=parsed.filename,
                        max_tokens=max_tokens,
                        retry_max_tokens=bigger,
                    )
                    max_tokens = bigger
                    continue
                log.warning("review_truncated_giving_up", filename=parsed.filename)
                return FileReview(filename=parsed.filename), total_usage

            text = next((b.text for b in resp.content if b.type == "text"), "")
            if not text:
                log.warning("review_empty_response", filename=parsed.filename)
                return FileReview(filename=parsed.filename), total_usage

            try:
                review = FileReview.model_validate_json(text)
            except ValidationError as exc:
                log.warning(
                    "review_parse_failed",
                    filename=parsed.filename,
                    stop_reason=resp.stop_reason,
                    error=str(exc),
                )
                return FileReview(filename=parsed.filename), total_usage

            # The model may echo a different filename; trust the file we asked about.
            review.filename = parsed.filename
            return review, total_usage

        return FileReview(filename=parsed.filename), total_usage

    def summarize_review(self, title: str, body: str) -> tuple[str, TokenUsage]:
        prompt = build_summary_prompt(title, body)
        try:
            resp = self._client.messages.create(
                model=self._settings.summary_model,
                max_tokens=1024,
                messages=[{"role": "user", "content": prompt}],
            )
        except anthropic.APIError as exc:
            log.error("summary_api_error", error=str(exc))
            return "", TokenUsage()

        usage = _usage_from_response(resp.usage)
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return text.strip(), usage

    def answer_comment(
        self, filename: str, diff_hunk: str, conversation: str
    ) -> tuple[str, TokenUsage]:
        prompt = build_comment_reply_prompt(filename, diff_hunk, conversation)
        try:
            resp = self._client.messages.create(
                model=self._settings.model,
                max_tokens=1024,
                messages=[{"role": "user", "content": prompt}],
            )
        except anthropic.APIError as exc:
            log.error("comment_reply_api_error", error=str(exc))
            return "", TokenUsage()

        usage = _usage_from_response(resp.usage)
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return text.strip(), usage

    def count_tokens(self, pr: PullRequestContext, parsed: ParsedFile) -> int:
        """Exact input-token count for a file's review request.

        Utility for cost estimation / eval. It is deliberately NOT used in the
        per-file budget gate: counting costs an extra round-trip per file, and the
        gate only needs the coarse char-based heuristic to cap pathological diffs.
        """
        try:
            resp = self._client.messages.count_tokens(
                model=self._settings.model,
                system=build_review_system_prompt(pr),
                messages=[{"role": "user", "content": build_review_user_prompt(parsed)}],
            )
        except anthropic.APIError as exc:
            log.warning("count_tokens_failed", filename=parsed.filename, error=str(exc))
            return 0
        return int(resp.input_tokens)
