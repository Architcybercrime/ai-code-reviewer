"""Domain models shared across the pipeline.

These Pydantic models are the contract between stages: the diff parser produces
``ParsedFile`` objects, the LLM layer returns ``FileReview`` objects validated
against this schema, and the GitHub client consumes ``ReviewFinding`` objects.

Using a strict, validated schema (instead of the reference's fragile ``LGTM``
string matching) is what makes the inline-comment placement reliable.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, model_validator


class Severity(str, Enum):
    """How serious a finding is. Drives whether/how prominently it is posted."""

    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"
    SUGGESTION = "suggestion"


#: Severity ordering (low -> high) for threshold comparisons.
SEVERITY_ORDER: dict[Severity, int] = {
    Severity.SUGGESTION: 0,
    Severity.MINOR: 1,
    Severity.MAJOR: 2,
    Severity.CRITICAL: 3,
}


def severity_at_least(value: Severity, threshold: Severity) -> bool:
    """True if ``value`` is as severe as (or more severe than) ``threshold``."""
    return SEVERITY_ORDER[value] >= SEVERITY_ORDER[threshold]


class Category(str, Enum):
    """The kind of issue, used for filtering and evaluation metrics."""

    BUG = "bug"
    SECURITY = "security"
    PERFORMANCE = "performance"
    MAINTAINABILITY = "maintainability"
    STYLE = "style"
    TESTING = "testing"
    DOCUMENTATION = "documentation"


class ReviewFinding(BaseModel):
    """A single actionable comment about a specific line in a file."""

    line: int = Field(
        ...,
        ge=1,
        description="1-based line number in the NEW version of the file that the "
        "comment applies to (for a range, this is the LAST line). Must be a line that "
        "was added or modified in the diff.",
    )
    end_line: int | None = Field(
        default=None,
        ge=1,
        description="Optional. For a multi-line finding, the FIRST line of the range "
        "(must be <= line). Omit for a single-line comment.",
    )
    severity: Severity
    category: Category
    title: str = Field(..., min_length=1, max_length=120)
    body: str = Field(..., min_length=1, description="Markdown explanation of the issue.")
    suggestion: str | None = Field(
        default=None,
        description="Optional replacement code for a GitHub suggested-change block.",
    )

    @model_validator(mode="after")
    def _normalize_range(self) -> ReviewFinding:
        # Tolerate the model emitting the range in either order; keep end_line as the
        # smaller (start) bound and drop it when it doesn't form a real range.
        if self.end_line is not None:
            if self.end_line > self.line:
                self.line, self.end_line = self.end_line, self.line
            if self.end_line == self.line:
                self.end_line = None
        return self


class FileReview(BaseModel):
    """The model's review output for one file. This is the JSON contract Claude returns."""

    filename: str
    summary: str = Field(default="", description="One-line summary of the changes in this file.")
    findings: list[ReviewFinding] = Field(default_factory=list)


class TokenUsage(BaseModel):
    """Token accounting for a single model call, including cache hits."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_creation_tokens=self.cache_creation_tokens + other.cache_creation_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
        )


class PullRequestContext(BaseModel):
    """Everything the reviewer needs to know about the PR being reviewed."""

    owner: str
    repo: str
    number: int
    title: str
    description: str = ""
    base_sha: str
    head_sha: str
    is_draft: bool = False
    # Extra reviewer guidance from the repo's .github/ai-review.yml, injected into
    # the system prompt for this run.
    extra_instructions: str = ""


class DiffLine(BaseModel):
    """A single line within a hunk, annotated for position mapping."""

    content: str
    # Line number in the new file (None for removed lines).
    new_lineno: int | None = None
    # Line number in the old file (None for added lines).
    old_lineno: int | None = None
    is_added: bool = False
    is_removed: bool = False
    is_context: bool = False


class DiffHunk(BaseModel):
    """A contiguous @@ ... @@ block of changes."""

    header: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[DiffLine] = Field(default_factory=list)

    def to_unified_text(self) -> str:
        """Render the hunk back to unified-diff text for inclusion in a prompt."""
        out = [self.header]
        for ln in self.lines:
            prefix = "+" if ln.is_added else "-" if ln.is_removed else " "
            out.append(f"{prefix}{ln.content}")
        return "\n".join(out)


class ParsedFile(BaseModel):
    """A single file's diff, parsed into hunks with line-position metadata."""

    filename: str
    # Previous path when a file was renamed.
    previous_filename: str | None = None
    is_added: bool = False
    is_removed: bool = False
    is_renamed: bool = False
    is_binary: bool = False
    hunks: list[DiffHunk] = Field(default_factory=list)
    # Set of line numbers in the NEW file that are valid targets for inline comments
    # (i.e. lines that were added or are part of a hunk's context on the right side).
    commentable_lines: set[int] = Field(default_factory=set)

    def unified_diff(self) -> str:
        """The full unified diff text for this file (all hunks)."""
        return "\n".join(h.to_unified_text() for h in self.hunks)


class ReviewResult(BaseModel):
    """Aggregate result of reviewing a whole PR."""

    summary: str = ""
    file_reviews: list[FileReview] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    skipped_files: list[str] = Field(default_factory=list)

    @property
    def all_findings(self) -> list[tuple[str, ReviewFinding]]:
        """Flatten to (filename, finding) pairs."""
        return [
            (fr.filename, finding) for fr in self.file_reviews for finding in fr.findings
        ]

    @property
    def total_findings(self) -> int:
        return sum(len(fr.findings) for fr in self.file_reviews)
