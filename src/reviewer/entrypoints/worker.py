"""RQ worker entrypoint — processes queued review jobs.

Run alongside the webhook server when ``REVIEWER_REDIS_URL`` is set:
    ai-review-worker
"""

from __future__ import annotations

import sys

from ..config import get_settings
from ..logging_config import configure_logging, get_logger

log = get_logger(__name__)


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)

    if not settings.redis_url:
        log.error("worker_no_redis_url", hint="set REVIEWER_REDIS_URL")
        return 2

    try:
        from redis import Redis
        from rq import Queue, Worker
    except ImportError:
        log.error("worker_missing_deps", hint="pip install 'ai-code-reviewer[redis]'")
        return 2

    connection = Redis.from_url(settings.redis_url)
    worker = Worker([Queue(settings.queue_name, connection=connection)], connection=connection)
    log.info("worker_started", queue=settings.queue_name)
    worker.work(with_scheduler=True)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
