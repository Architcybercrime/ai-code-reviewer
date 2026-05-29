"""Conversational replies to review comments.

When a developer mentions the bot (``@ai-reviewer``) in a pull-request review comment,
this handler reconstructs the thread, includes the diff hunk for context, asks Claude,
and posts a threaded reply. This restores the interactive capability the reference
action had, but on top of the structured pipeline.
"""

from __future__ import annotations

from typing import Any

from .config import Settings
from .github_client import GitHubClient
from .llm.base import LLMProvider
from .logging_config import get_logger

log = get_logger(__name__)


class CommentReplyHandler:
    def __init__(self, settings: Settings, github: GitHubClient, llm: LLMProvider) -> None:
        self._settings = settings
        self._github = github
        self._llm = llm

    def handle(self, owner: str, repo: str, number: int, comment_id: int) -> bool:
        """Reply if the comment mentions the bot. Returns True if a reply was posted."""
        comment = self._github.get_review_comment(owner, repo, comment_id)
        body = comment.get("body", "") or ""

        if self._settings.bot_mention.lower() not in body.lower():
            return False
        # Don't answer our own messages (loop guard).
        if (comment.get("user") or {}).get("type") == "Bot":
            return False

        conversation = self._build_conversation(owner, repo, number, comment)
        reply, usage = self._llm.answer_comment(
            filename=comment.get("path", ""),
            diff_hunk=comment.get("diff_hunk", ""),
            conversation=conversation,
        )
        if not reply:
            log.warning("comment_reply_empty", comment_id=comment_id)
            return False

        self._github.reply_to_review_comment(owner, repo, number, comment_id, reply)
        log.info(
            "comment_reply_posted",
            comment_id=comment_id,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
        )
        return True

    def _build_conversation(
        self, owner: str, repo: str, number: int, comment: dict[str, Any]
    ) -> str:
        """Reconstruct the thread (root + replies) as 'user: body' lines, oldest first."""
        root_id = comment.get("in_reply_to_id") or comment.get("id")
        try:
            all_comments = self._github.list_review_comments(owner, repo, number)
        except Exception as exc:  # best-effort context
            log.warning("thread_fetch_failed", error=str(exc))
            all_comments = [comment]

        thread = [
            c
            for c in all_comments
            if c.get("id") == root_id or c.get("in_reply_to_id") == root_id
        ]
        if comment not in thread:
            thread.append(comment)
        thread.sort(key=lambda c: c.get("created_at") or "")

        lines = [
            f"{(c.get('user') or {}).get('login', 'user')}: {c.get('body', '')}"
            for c in thread
        ]
        return "\n".join(lines)
