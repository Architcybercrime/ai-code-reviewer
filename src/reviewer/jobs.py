"""Job functions executed by a worker (or inline).

``run_review_job`` is a top-level, importable function with simple serializable
arguments so it can be enqueued to RQ and executed in a separate worker process.
"""

from __future__ import annotations

from .logging_config import get_logger
from .service import build_pipeline

log = get_logger(__name__)


def run_review_job(owner: str, repo: str, number: int) -> None:
    """Build a pipeline from the environment and review the given PR.

    Runs in the worker process for the queued path, or in a FastAPI background
    task for the inline path. Never raises — failures are logged.
    """
    try:
        build_pipeline().run(owner, repo, number)
    except Exception as exc:  # a job failure must not take down the worker
        log.error("review_job_failed", owner=owner, repo=repo, number=number, error=str(exc))
