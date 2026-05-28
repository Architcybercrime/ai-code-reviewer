"""Render findings into GitHub comment bodies and compute dedup signatures.

Each inline comment embeds a hidden signature marker. On a re-run we read the
existing comments, extract their signatures, and skip findings we've already
posted — this is what makes the review *incremental* instead of re-posting every
finding on every push (a concrete fix over the reference action).
"""

from __future__ import annotations

import hashlib
import re

from .schemas import ReviewFinding, Severity

SUMMARY_MARKER = "<!-- ai-code-reviewer:summary -->"
_FINDING_MARKER_RE = re.compile(r"<!-- ai-code-reviewer:finding:([0-9a-f]{12}) -->")

_SEVERITY_LABEL = {
    Severity.CRITICAL: "Critical",
    Severity.MAJOR: "Major",
    Severity.MINOR: "Minor",
    Severity.SUGGESTION: "Suggestion",
}


def finding_signature(path: str, finding: ReviewFinding) -> str:
    """A stable 12-char id for a finding, used for dedup across runs."""
    raw = f"{path}:{finding.line}:{finding.title}".encode()
    return hashlib.sha1(raw).hexdigest()[:12]


def _finding_marker(signature: str) -> str:
    return f"<!-- ai-code-reviewer:finding:{signature} -->"


def format_comment_body(path: str, finding: ReviewFinding) -> str:
    """Render a single inline review comment in Markdown."""
    label = _SEVERITY_LABEL[finding.severity]
    parts = [f"**[{label}] {finding.title}** _({finding.category.value})_", "", finding.body.strip()]
    if finding.suggestion:
        parts += ["", "```suggestion", finding.suggestion.rstrip("\n"), "```"]
    parts += ["", _finding_marker(finding_signature(path, finding))]
    return "\n".join(parts)


def extract_finding_signatures(bodies: list[str]) -> set[str]:
    """Pull all finding signatures out of a list of existing comment bodies."""
    found: set[str] = set()
    for body in bodies:
        found.update(_FINDING_MARKER_RE.findall(body or ""))
    return found


def format_summary_comment(summary_markdown: str, *, total_findings: int, skipped: int) -> str:
    """Wrap the PR-level summary with the marker and a small footer."""
    footer = f"_Found {total_findings} finding(s)._"
    if skipped:
        footer += f" _Skipped {skipped} file(s) (binary/too large/filtered)._"
    return "\n\n".join(
        [
            SUMMARY_MARKER,
            "## AI Code Review",
            summary_markdown.strip() or "_No summary produced._",
            "---",
            footer,
            "_Reviewed by [ai-code-reviewer](https://github.com/architagrawal/ai-code-reviewer) "
            "powered by Claude._",
        ]
    )
