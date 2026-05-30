"""Versioned prompt templates and diff rendering.

Bumping ``PROMPT_VERSION`` whenever a template changes lets the evaluation harness
attribute score changes to prompt changes — this is the "experiment tracking /
prompt versioning" piece of the lifecycle.

Design choices vs. the reference action:
- A single structured request per file replaces the reference's multi-turn
  "reply OK to confirm" chain (summarize-begin -> per-file -> per-patch).
- The diff is rendered with explicit NEW-file line numbers so the model cites the
  exact line to comment on, instead of us guessing the line from the hunk header.
- The instructions follow the coverage-oriented guidance for code review: report
  findings with confidence/severity rather than silently self-filtering.
"""

from __future__ import annotations

from ..schemas import ParsedFile, PullRequestContext

PROMPT_VERSION = "2026-05-30.1"

_SYSTEM_TEMPLATE = """\
You are a meticulous senior software engineer performing a pull-request code review.

You uncover real defects: logic errors, off-by-one and boundary bugs, null/None and \
undefined access, race conditions and concurrency hazards, resource leaks, incorrect \
error handling, security vulnerabilities (injection, SSRF, path traversal, secrets in \
code, unsafe deserialization, missing authz), API misuse, and broken invariants. You \
also note meaningful maintainability, performance, testing, and documentation gaps.

Review guidance:
- Goal is COVERAGE: report every issue you find, including lower-confidence or \
lower-severity ones. A downstream step filters and ranks; do not pre-filter for \
importance here.
- Only comment on lines that were ADDED or are visible in the provided diff. Each \
finding must reference a NEW-file line number shown in the annotated diff (the number \
in the left gutter). Never invent line numbers. For an issue spanning several lines, \
set `line` to the LAST line and `end_line` to the FIRST line of the range; otherwise \
omit `end_line`.
- Be specific and actionable. When a concrete fix is small and unambiguous, include a \
`suggestion` containing only the replacement code for that line (no diff markers, no \
surrounding lines).
- Do not restate what the code does, praise the code, or produce style nits that a \
formatter/linter would catch unless they impair correctness or readability materially.
- If a file has no real issues, return an empty `findings` list.

Severity scale: critical (data loss, security hole, crash, incorrect result) > major \
(likely bug or significant risk) > minor (small bug or real smell) > suggestion \
(optional improvement).

This is the pull request under review:
Title: {title}

Description:
{description}
{summary_block}"""

_USER_TEMPLATE = """\
Review the following change to `{filename}`.

The diff below shows the change. The left-gutter number is the line number in the NEW \
version of the file; `+` marks an added line, `-` a removed line, and a blank marker is \
unchanged context. Reference only NEW-file line numbers (lines with a number shown).

```diff
{annotated_diff}
```

Return your review as the structured object: a one-line `summary` of this file's change \
and a list of `findings`."""

_SUMMARY_TEMPLATE = """\
You are summarizing a code review for a pull request titled "{title}".

Below are per-file summaries and the findings raised during review. Write a concise \
PR-level review summary in Markdown for a maintainer:
- A 2-4 sentence high-level overview of what the PR does.
- A short bullet list of the most important findings (group similar ones), ordered by \
severity. Omit if there are none and say the change looks good.

Keep it under 200 words. Do not invent findings that are not listed.

Per-file summaries and findings:
{body}"""


def render_annotated_diff(parsed: ParsedFile) -> str:
    """Render a file's hunks with NEW-file line numbers in the gutter."""
    lines: list[str] = []
    for hunk in parsed.hunks:
        lines.append(hunk.header)
        for ln in hunk.lines:
            if ln.is_added:
                marker = "+"
                gutter = f"{ln.new_lineno:>6}"
            elif ln.is_removed:
                marker = "-"
                gutter = " " * 6
            else:
                marker = " "
                gutter = f"{ln.new_lineno:>6}" if ln.new_lineno is not None else " " * 6
            lines.append(f"{gutter} {marker} {ln.content}")
    return "\n".join(lines)


def build_review_system_prompt(pr: PullRequestContext, pr_summary: str = "") -> str:
    """Build the cacheable system prompt (stable across files within one run)."""
    summary_block = ""
    if pr_summary.strip():
        summary_block = f"\nReview summary so far:\n{pr_summary.strip()}\n"
    if pr.extra_instructions.strip():
        summary_block += (
            "\nProject-specific review instructions (from .github/ai-review.yml):\n"
            f"{pr.extra_instructions.strip()}\n"
        )
    return _SYSTEM_TEMPLATE.format(
        title=pr.title or "(no title)",
        description=(pr.description or "(no description provided)").strip(),
        summary_block=summary_block,
    )


def build_review_user_prompt(parsed: ParsedFile) -> str:
    """Build the per-file user message."""
    return _USER_TEMPLATE.format(
        filename=parsed.filename,
        annotated_diff=render_annotated_diff(parsed),
    )


def build_summary_prompt(title: str, body: str) -> str:
    """Build the PR-level summary prompt."""
    return _SUMMARY_TEMPLATE.format(title=title or "(no title)", body=body)


_COMMENT_REPLY_TEMPLATE = """\
You are `@ai-reviewer`, an AI code-review assistant. A developer is talking to you in a \
review-comment thread on `{filename}`. Answer their latest message directly and \
concisely (a few sentences). If they ask for a fix, provide the corrected code in a \
fenced block. Don't restate the whole diff. Use Markdown.

Diff context for this thread:
```diff
{diff_hunk}
```

Conversation so far (oldest first):
{conversation}

Write only your reply."""


def build_comment_reply_prompt(filename: str, diff_hunk: str, conversation: str) -> str:
    """Build the prompt for replying within a review-comment thread."""
    return _COMMENT_REPLY_TEMPLATE.format(
        filename=filename or "(unknown file)",
        diff_hunk=diff_hunk or "(no diff context available)",
        conversation=conversation or "(no prior messages)",
    )
