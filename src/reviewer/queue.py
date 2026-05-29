"""Optional Redis/RQ-backed review queue.

The webhook uses this when ``REVIEWER_REDIS_URL`` is set: deliveries are enqueued
to Redis and processed by a separate worker (``ai-review-worker``), so reviews
survive a server restart and scale horizontally. When unset, ``build_queue``
returns ``None`` and the webhook falls back to in-process background tasks.

``redis`` / ``rq`` are an optional dependency (``pip install ai-code-reviewer[redis]``)
and are imported lazily so the core install and import path stay dependency-free.
"""

from __future__ import annotations

from typing import Protocol

from .config import Settings
from .jobs import run_review_job
from .logging_config import get_logger

log = get_logger(__name__)


class ReviewQueue(Protocol):
    def enqueue(self, owner: str, repo: str, number: int) -> None: ...


class RQReviewQueue:
    """RQ-backed implementation. Lazily constructs the Redis connection."""

    def __init__(self, redis_url: str, queue_name: str) -> None:
        try:
            from redis import Redis
            from rq import Queue
        except ImportError as exc:  # pragma: no cover - exercised only without the extra
            raise RuntimeError(
                "Redis queue requested but 'redis'/'rq' are not installed. "
                "Install with: pip install 'ai-code-reviewer[redis]'"
            ) from exc
        self._queue = Queue(queue_name, connection=Redis.from_url(redis_url))

    def enqueue(self, owner: str, repo: str, number: int) -> None:
        self._queue.enqueue(run_review_job, owner, repo, number)
        log.info("review_enqueued", owner=owner, repo=repo, number=number)


def build_queue(settings: Settings) -> ReviewQueue | None:
    """Return an RQ queue if a Redis URL is configured, else None (inline mode)."""
    if not settings.redis_url:
        return None
    return RQReviewQueue(settings.redis_url, settings.queue_name)
