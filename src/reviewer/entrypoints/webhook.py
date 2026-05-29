"""FastAPI webhook server entrypoint.

Receives GitHub ``pull_request`` webhook deliveries, verifies the HMAC signature,
and runs the review pipeline in a background task so the endpoint returns quickly
(GitHub expects a fast 2xx ack).

Run with:
    uvicorn reviewer.entrypoints.webhook:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections import deque
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, Request, Response

from ..comment_reply import CommentReplyHandler
from ..config import Settings, get_settings
from ..logging_config import get_logger
from ..pipeline import ReviewPipeline
from ..queue import ReviewQueue, build_queue
from ..service import build_comment_handler, build_pipeline

log = get_logger(__name__)

# PR actions worth reviewing. Edits/labels/assignments don't change the diff.
_REVIEWABLE_ACTIONS = {"opened", "synchronize", "reopened", "ready_for_review"}

# Valid GitHub owner/repo characters — guards against path injection when these
# payload fields are interpolated into API URLs.
_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class _SeenDeliveries:
    """Bounded set of recently-seen webhook delivery IDs (idempotency).

    GitHub retries deliveries on non-2xx and occasionally re-sends; without this a
    retry would trigger a duplicate review. In-memory and per-process only — a
    multi-replica deployment should back this with a shared store (e.g. Redis).
    """

    def __init__(self, capacity: int = 2048) -> None:
        self._order: deque[str] = deque(maxlen=capacity)
        self._set: set[str] = set()

    def seen(self, delivery_id: str) -> bool:
        """Return True if already seen; otherwise record it and return False."""
        if not delivery_id:
            return False
        if delivery_id in self._set:
            return True
        if len(self._order) == self._order.maxlen:
            self._set.discard(self._order[0])
        self._order.append(delivery_id)
        self._set.add(delivery_id)
        return False


def verify_signature(
    secret: str, body: bytes, signature_header: str | None, allow_insecure: bool = False
) -> bool:
    """Constant-time HMAC-SHA256 verification of a GitHub webhook delivery.

    With no secret configured, verification can only pass when ``allow_insecure`` is
    explicitly enabled (local dev); otherwise the request is rejected (secure default).
    """
    if not secret:
        return allow_insecure
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


def create_app(
    settings: Settings | None = None,
    pipeline: ReviewPipeline | None = None,
    queue: ReviewQueue | None = None,
    comment_handler: CommentReplyHandler | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    # If a Redis URL is configured, enqueue jobs to a durable worker; otherwise run
    # inline via background tasks. A queue may also be injected (tests).
    review_queue = queue or build_queue(settings)
    # Allow injecting a pipeline / comment handler (tests); otherwise build lazily on
    # first use so the app can import without credentials present.
    state: dict[str, ReviewPipeline | None] = {"pipeline": pipeline}
    handler_state: dict[str, CommentReplyHandler | None] = {"handler": comment_handler}
    seen = _SeenDeliveries()

    if not settings.github_webhook_secret.get_secret_value():
        if settings.allow_insecure_webhook:
            log.warning(
                "webhook_signature_verification_disabled",
                hint="REVIEWER_ALLOW_INSECURE_WEBHOOK is on — dev only",
            )
        else:
            log.warning(
                "webhook_secret_missing",
                hint="set GITHUB_WEBHOOK_SECRET; all deliveries are rejected until then",
            )

    def get_pipeline() -> ReviewPipeline:
        existing = state["pipeline"]
        if existing is not None:
            return existing
        built = build_pipeline(settings)
        state["pipeline"] = built
        return built

    def get_comment_handler() -> CommentReplyHandler:
        existing = handler_state["handler"]
        if existing is not None:
            return existing
        built = build_comment_handler(settings)
        handler_state["handler"] = built
        return built

    app = FastAPI(title="AI Code Reviewer", version="0.1.0")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/webhook")
    async def webhook(
        request: Request,
        background_tasks: BackgroundTasks,
        x_github_event: str | None = Header(default=None),
        x_hub_signature_256: str | None = Header(default=None),
        x_github_delivery: str | None = Header(default=None),
    ) -> Response:
        body = await request.body()

        if not verify_signature(
            settings.github_webhook_secret.get_secret_value(),
            body,
            x_hub_signature_256,
            allow_insecure=settings.allow_insecure_webhook,
        ):
            log.warning("webhook_bad_signature")
            return Response(content='{"status":"invalid signature"}', status_code=401,
                            media_type="application/json")

        if x_github_event == "ping":
            return Response(content='{"status":"pong"}', media_type="application/json")

        if x_github_event not in ("pull_request", "pull_request_review_comment"):
            return Response(content='{"status":"ignored"}', media_type="application/json")

        try:
            payload: dict[str, Any] = json.loads(body)
        except json.JSONDecodeError:
            return Response(content='{"status":"bad payload"}', status_code=400,
                            media_type="application/json")

        if x_github_delivery and seen.seen(x_github_delivery):
            log.info("webhook_duplicate_delivery", delivery=x_github_delivery)
            return Response(content='{"status":"duplicate"}', media_type="application/json")

        try:
            owner = payload["repository"]["owner"]["login"]
            repo = payload["repository"]["name"]
            number = int(payload["pull_request"]["number"])
        except (KeyError, TypeError, ValueError):
            return Response(content='{"status":"missing fields"}', status_code=400,
                            media_type="application/json")

        if not (_SLUG_RE.match(owner) and _SLUG_RE.match(repo)):
            log.warning("webhook_invalid_slug", owner=owner, repo=repo)
            return Response(content='{"status":"invalid repository"}', status_code=400,
                            media_type="application/json")

        if x_github_event == "pull_request_review_comment":
            return _handle_review_comment(payload, owner, repo, number, background_tasks,
                                          get_comment_handler)

        action = payload.get("action")
        if action not in _REVIEWABLE_ACTIONS:
            return Response(content='{"status":"skipped action"}', media_type="application/json")

        log.info("webhook_queued", owner=owner, repo=repo, number=number, action=action)
        if review_queue is not None:
            review_queue.enqueue(owner, repo, number)
        else:
            background_tasks.add_task(_run_safe, get_pipeline(), owner, repo, number)
        return Response(content='{"status":"queued"}', status_code=202,
                        media_type="application/json")

    return app


def _json_response(status: str, code: int = 200) -> Response:
    return Response(content=f'{{"status":"{status}"}}', status_code=code,
                    media_type="application/json")


def _handle_review_comment(
    payload: dict[str, Any],
    owner: str,
    repo: str,
    number: int,
    background_tasks: BackgroundTasks,
    get_comment_handler: Any,
) -> Response:
    """Dispatch a pull_request_review_comment 'created' event to the reply handler."""
    if payload.get("action") != "created":
        return _json_response("skipped action")
    comment = payload.get("comment") or {}
    # Loop guard: never reply to a bot's own comment.
    if (comment.get("user") or {}).get("type") == "Bot":
        return _json_response("skipped bot")
    comment_id = comment.get("id")
    if not isinstance(comment_id, int):
        return _json_response("missing fields", 400)

    log.info("comment_reply_queued", owner=owner, repo=repo, number=number, comment_id=comment_id)
    background_tasks.add_task(_reply_safe, get_comment_handler(), owner, repo, number, comment_id)
    return _json_response("queued", 202)


def _run_safe(pipeline: ReviewPipeline, owner: str, repo: str, number: int) -> None:
    """Run the pipeline, logging (not raising) on failure — it's a background task."""
    try:
        pipeline.run(owner, repo, number)
    except Exception as exc:  # background task must not crash the worker
        log.error("webhook_review_failed", owner=owner, repo=repo, number=number, error=str(exc))


def _reply_safe(
    handler: CommentReplyHandler, owner: str, repo: str, number: int, comment_id: int
) -> None:
    """Run the comment reply handler, logging (not raising) on failure."""
    try:
        handler.handle(owner, repo, number, comment_id)
    except Exception as exc:  # background task must not crash the worker
        log.error("webhook_reply_failed", owner=owner, repo=repo, number=number, error=str(exc))


app = create_app()
