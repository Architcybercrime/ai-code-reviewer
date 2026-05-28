"""Command-line / GitHub Action entrypoint.

Resolves the target PR from explicit flags or the GitHub Actions environment
(``GITHUB_REPOSITORY`` + the event payload at ``GITHUB_EVENT_PATH``), runs the
review pipeline, and writes Action outputs.

Usage:
    ai-review --owner octocat --repo hello --pr 42
    ai-review            # inside GitHub Actions, auto-detected from the event
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from ..config import get_settings
from ..logging_config import get_logger
from ..service import build_pipeline

log = get_logger(__name__)


def _resolve_target(args: argparse.Namespace) -> tuple[str, str, int]:
    """Determine (owner, repo, number) from flags or the Actions environment."""
    owner, repo, number = args.owner, args.repo, args.pr

    repo_slug = os.environ.get("GITHUB_REPOSITORY")  # "owner/repo"
    if (not owner or not repo) and repo_slug and "/" in repo_slug:
        env_owner, env_repo = repo_slug.split("/", 1)
        owner = owner or env_owner
        repo = repo or env_repo

    if number is None:
        number = _pr_number_from_event()

    if not owner or not repo or number is None:
        raise SystemExit(
            "Could not resolve target PR. Provide --owner/--repo/--pr or run inside "
            "a GitHub Actions pull_request event."
        )
    return owner, repo, int(number)


def _pr_number_from_event() -> int | None:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path or not os.path.exists(event_path):
        return None
    try:
        with open(event_path, encoding="utf-8") as fh:
            event = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None
    if "pull_request" in event and isinstance(event["pull_request"], dict):
        num = event["pull_request"].get("number")
    else:
        num = event.get("number")
    return int(num) if num is not None else None


def _write_action_outputs(**outputs: object) -> None:
    out_file = os.environ.get("GITHUB_OUTPUT")
    if not out_file:
        return
    with open(out_file, "a", encoding="utf-8") as fh:
        for key, value in outputs.items():
            fh.write(f"{key}={value}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI code reviewer for GitHub pull requests.")
    parser.add_argument("--owner", help="Repository owner")
    parser.add_argument("--repo", help="Repository name")
    parser.add_argument("--pr", type=int, help="Pull request number")
    parser.add_argument(
        "--dry-run", action="store_true", help="Run the review but do not post to GitHub"
    )
    args = parser.parse_args(argv)

    owner, repo, number = _resolve_target(args)
    settings = get_settings()
    pipeline = build_pipeline(settings)

    result = pipeline.run(owner, repo, number, post=not args.dry_run)

    _write_action_outputs(
        findings=result.total_findings,
        files_reviewed=len(result.file_reviews),
        skipped=len(result.skipped_files),
    )
    log.info(
        "cli_done",
        findings=result.total_findings,
        dry_run=args.dry_run,
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
