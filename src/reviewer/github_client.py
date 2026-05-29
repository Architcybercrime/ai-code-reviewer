"""Thin GitHub REST client for the review workflow.

Uses the REST API directly (via httpx) so we can post line-anchored review comments
with the modern ``line`` + ``side`` fields and upsert a single summary comment by
marker — both more reliable than the diff-``position`` approach the reference relied on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from .logging_config import get_logger
from .schemas import PullRequestContext

log = get_logger(__name__)

_API_VERSION = "2022-11-28"


@dataclass
class ChangedFile:
    filename: str
    patch: str | None
    status: str
    previous_filename: str | None = None


@dataclass
class InlineComment:
    path: str
    line: int  # last line of the range (single line if start_line is None)
    body: str
    start_line: int | None = None  # first line of a multi-line range


class GitHubError(RuntimeError):
    pass


class GitHubClient:
    """Minimal GitHub REST client scoped to PR review operations."""

    def __init__(
        self,
        token: str,
        base_url: str = "https://api.github.com",
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=30.0)
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": _API_VERSION,
        }

    # -- low-level helpers -------------------------------------------------

    def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        resp = self._client.get(f"{self._base_url}{path}", headers=self._headers, params=params)
        if resp.status_code >= 400:
            raise GitHubError(f"GET {path} -> {resp.status_code}: {resp.text}")
        return resp

    def _paginate(self, path: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            resp = self._get(path, params={"per_page": 100, "page": page})
            batch = resp.json()
            if not batch:
                break
            items.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        return items

    # -- read --------------------------------------------------------------

    def get_pull(self, owner: str, repo: str, number: int) -> PullRequestContext:
        data = self._get(f"/repos/{owner}/{repo}/pulls/{number}").json()
        return PullRequestContext(
            owner=owner,
            repo=repo,
            number=number,
            title=data.get("title") or "",
            description=data.get("body") or "",
            base_sha=data["base"]["sha"],
            head_sha=data["head"]["sha"],
        )

    def list_files(self, owner: str, repo: str, number: int) -> list[ChangedFile]:
        raw = self._paginate(f"/repos/{owner}/{repo}/pulls/{number}/files")
        return [
            ChangedFile(
                filename=f["filename"],
                patch=f.get("patch"),
                status=f.get("status", "modified"),
                previous_filename=f.get("previous_filename"),
            )
            for f in raw
        ]

    def list_review_comment_bodies(self, owner: str, repo: str, number: int) -> list[str]:
        """Existing inline review-comment bodies (for dedup)."""
        raw = self._paginate(f"/repos/{owner}/{repo}/pulls/{number}/comments")
        return [c.get("body", "") for c in raw]

    # -- write -------------------------------------------------------------

    def post_review(
        self,
        owner: str,
        repo: str,
        number: int,
        head_sha: str,
        comments: list[InlineComment],
        body: str = "",
    ) -> None:
        """Create a COMMENT review with inline comments. No-op if there are none."""
        if not comments and not body:
            return
        payload: dict[str, Any] = {
            "commit_id": head_sha,
            "event": "COMMENT",
            "body": body,
            "comments": [self._comment_payload(c) for c in comments],
        }
        resp = self._client.post(
            f"{self._base_url}/repos/{owner}/{repo}/pulls/{number}/reviews",
            headers=self._headers,
            json=payload,
        )
        if resp.status_code >= 400:
            raise GitHubError(f"create review -> {resp.status_code}: {resp.text}")

    @staticmethod
    def _comment_payload(c: InlineComment) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "path": c.path,
            "line": c.line,
            "side": "RIGHT",
            "body": c.body,
        }
        if c.start_line is not None and c.start_line < c.line:
            payload["start_line"] = c.start_line
            payload["start_side"] = "RIGHT"
        return payload

    def upsert_summary_comment(
        self, owner: str, repo: str, number: int, body: str, marker: str
    ) -> None:
        """Create or update the single marked summary comment on the PR."""
        existing = self._paginate(f"/repos/{owner}/{repo}/issues/{number}/comments")
        target = next((c for c in existing if marker in (c.get("body") or "")), None)
        if target is not None:
            resp = self._client.patch(
                f"{self._base_url}/repos/{owner}/{repo}/issues/comments/{target['id']}",
                headers=self._headers,
                json={"body": body},
            )
        else:
            resp = self._client.post(
                f"{self._base_url}/repos/{owner}/{repo}/issues/{number}/comments",
                headers=self._headers,
                json={"body": body},
            )
        if resp.status_code >= 400:
            raise GitHubError(f"upsert summary -> {resp.status_code}: {resp.text}")
