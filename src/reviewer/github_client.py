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
            is_draft=bool(data.get("draft", False)),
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

    def get_file_text(self, owner: str, repo: str, path: str, ref: str) -> str | None:
        """Return a file's raw text at a ref, or None if it doesn't exist (404)."""
        headers = {**self._headers, "Accept": "application/vnd.github.raw+json"}
        resp = self._client.get(
            f"{self._base_url}/repos/{owner}/{repo}/contents/{path}",
            headers=headers,
            params={"ref": ref},
        )
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise GitHubError(f"get contents {path} -> {resp.status_code}: {resp.text}")
        return resp.text

    def get_review_comment(self, owner: str, repo: str, comment_id: int) -> dict[str, Any]:
        """Fetch a single PR review comment (has body, diff_hunk, path, in_reply_to_id)."""
        result: dict[str, Any] = self._get(
            f"/repos/{owner}/{repo}/pulls/comments/{comment_id}"
        ).json()
        return result

    def list_review_comments(self, owner: str, repo: str, number: int) -> list[dict[str, Any]]:
        """All review comments on a PR (full objects, for thread reconstruction)."""
        return self._paginate(f"/repos/{owner}/{repo}/pulls/{number}/comments")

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
        # A single comment on a line GitHub considers outside the diff makes the whole
        # batched review 422. Don't lose every comment — fall back to posting each one
        # individually and skip only the offending ones.
        if resp.status_code == 422 and comments:
            log.warning("review_batch_rejected_falling_back", detail=resp.text[:200])
            self._post_comments_individually(owner, repo, number, head_sha, comments)
            return
        if resp.status_code >= 400:
            raise GitHubError(f"create review -> {resp.status_code}: {resp.text}")

    def _post_comments_individually(
        self,
        owner: str,
        repo: str,
        number: int,
        head_sha: str,
        comments: list[InlineComment],
    ) -> None:
        """Best-effort per-comment posting; skips comments GitHub rejects."""
        posted = 0
        for c in comments:
            payload = {**self._comment_payload(c), "commit_id": head_sha}
            resp = self._client.post(
                f"{self._base_url}/repos/{owner}/{repo}/pulls/{number}/comments",
                headers=self._headers,
                json=payload,
            )
            if resp.status_code >= 400:
                log.warning(
                    "inline_comment_rejected", path=c.path, line=c.line, status=resp.status_code
                )
                continue
            posted += 1
        log.info("inline_comments_posted_individually", posted=posted, total=len(comments))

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

    def reply_to_review_comment(
        self, owner: str, repo: str, number: int, comment_id: int, body: str
    ) -> None:
        """Post a threaded reply to an existing review comment."""
        resp = self._client.post(
            f"{self._base_url}/repos/{owner}/{repo}/pulls/{number}/comments/{comment_id}/replies",
            headers=self._headers,
            json={"body": body},
        )
        if resp.status_code >= 400:
            raise GitHubError(f"reply to comment -> {resp.status_code}: {resp.text}")

    def create_check_run(
        self,
        owner: str,
        repo: str,
        head_sha: str,
        *,
        name: str,
        conclusion: str,
        title: str,
        summary: str,
        annotations: list[dict[str, Any]],
    ) -> None:
        """Create a completed Check Run. Annotations are capped at 50 by GitHub."""
        payload: dict[str, Any] = {
            "name": name,
            "head_sha": head_sha,
            "status": "completed",
            "conclusion": conclusion,
            "output": {"title": title, "summary": summary, "annotations": annotations[:50]},
        }
        resp = self._client.post(
            f"{self._base_url}/repos/{owner}/{repo}/check-runs",
            headers=self._headers,
            json=payload,
        )
        if resp.status_code >= 400:
            raise GitHubError(f"create check-run -> {resp.status_code}: {resp.text}")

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
