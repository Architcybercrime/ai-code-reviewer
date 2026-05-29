"""Review pipeline orchestration.

Stages: ingest (fetch PR + diff) -> filter/parse -> review (concurrent Claude calls)
-> aggregate + dedup -> post (inline comments + summary). Each stage emits structured
log events with token/cost counters for monitoring.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .config import Settings
from .diff_parser import nearest_commentable_line, parse_file_patch
from .formatting import (
    SUMMARY_MARKER,
    extract_finding_signatures,
    finding_signature,
    format_comment_body,
    format_summary_comment,
)
from .github_client import ChangedFile, GitHubClient, InlineComment
from .llm.base import LLMProvider
from .logging_config import get_logger
from .path_filter import PathFilter
from .schemas import (
    FileReview,
    ParsedFile,
    PullRequestContext,
    ReviewFinding,
    ReviewResult,
    TokenUsage,
)

log = get_logger(__name__)


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token) to budget per-file diff size."""
    return len(text) // 4


class ReviewPipeline:
    def __init__(self, settings: Settings, github: GitHubClient, llm: LLMProvider) -> None:
        self._settings = settings
        self._github = github
        self._llm = llm
        self._path_filter = PathFilter(settings.path_filters)

    def run(self, owner: str, repo: str, number: int, *, post: bool = True) -> ReviewResult:
        pr = self._github.get_pull(owner, repo, number)
        files = self._github.list_files(owner, repo, number)
        log.info("review_started", owner=owner, repo=repo, number=number, files=len(files))

        parsed_files, skipped = self._select_files(files)

        if not parsed_files:
            result = ReviewResult(summary="No reviewable changes found.", skipped_files=skipped)
            if post:
                self._post(pr, result, comments=[])
            return result

        file_reviews, usage = self._review_concurrently(pr, parsed_files)

        parsed_by_name = {p.filename: p for p in parsed_files}
        comments, posted_reviews = self._build_comments(file_reviews, parsed_by_name, owner, repo, number)

        summary_text, summary_usage = self._summarize(pr, posted_reviews)
        usage = usage + summary_usage

        result = ReviewResult(
            summary=summary_text,
            file_reviews=posted_reviews,
            usage=usage,
            skipped_files=skipped,
        )

        if post:
            self._post(pr, result, comments)

        log.info(
            "review_complete",
            number=number,
            findings=result.total_findings,
            comments_posted=len(comments),
            skipped=len(skipped),
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
        )
        return result

    # -- stages ------------------------------------------------------------

    def _select_files(self, files: list[ChangedFile]) -> tuple[list[ParsedFile], list[str]]:
        parsed_files: list[ParsedFile] = []
        skipped: list[str] = [f.filename for f in files if not self._path_filter.check(f.filename)]
        eligible = [f for f in files if self._path_filter.check(f.filename)]

        if self._settings.max_files > 0 and len(eligible) > self._settings.max_files:
            log.warning("too_many_files", eligible=len(eligible), max_files=self._settings.max_files)
            skipped.extend(f.filename for f in eligible[self._settings.max_files :])
            eligible = eligible[: self._settings.max_files]

        for f in eligible:
            parsed = parse_file_patch(
                f.filename, f.patch, status=f.status, previous_filename=f.previous_filename
            )
            if parsed is None or parsed.is_binary or not parsed.hunks:
                skipped.append(f.filename)
                continue
            if estimate_tokens(parsed.unified_diff()) > self._settings.max_diff_tokens_per_file:
                log.info("skip_large_diff", filename=f.filename)
                skipped.append(f.filename)
                continue
            parsed_files.append(parsed)

        return parsed_files, skipped

    def _review_concurrently(
        self, pr: PullRequestContext, parsed_files: list[ParsedFile]
    ) -> tuple[list[FileReview], TokenUsage]:
        usage = TokenUsage()
        reviews: list[FileReview] = []

        def _review(parsed: ParsedFile) -> tuple[FileReview, TokenUsage]:
            return self._llm.review_file(pr, parsed)

        # Cache-aware fan-out: review the first file alone to write the prompt-cache
        # entry for the shared PR system prompt, then run the rest concurrently so
        # they READ the cache. Firing all of them in parallel would make every
        # request a simultaneous cache miss (the entry is only readable once the
        # first response has started streaming).
        first_review, first_usage = _review(parsed_files[0])
        reviews.append(first_review)
        usage = usage + first_usage

        rest = parsed_files[1:]
        if rest:
            with ThreadPoolExecutor(max_workers=self._settings.concurrency) as pool:
                for review, file_usage in pool.map(_review, rest):
                    reviews.append(review)
                    usage = usage + file_usage
        return reviews, usage

    def _build_comments(
        self,
        file_reviews: list[FileReview],
        parsed_by_name: dict[str, ParsedFile],
        owner: str,
        repo: str,
        number: int,
    ) -> tuple[list[InlineComment], list[FileReview]]:
        """Snap finding lines to the diff, dedup against existing + within-run, format."""
        existing = extract_finding_signatures(
            self._github.list_review_comment_bodies(owner, repo, number)
        )
        seen: set[str] = set(existing)
        comments: list[InlineComment] = []
        posted_reviews: list[FileReview] = []

        for review in file_reviews:
            parsed = parsed_by_name.get(review.filename)
            kept: list[ReviewFinding] = []
            for finding in review.findings:
                snapped = nearest_commentable_line(parsed, finding.line) if parsed else None
                if snapped is None:
                    log.info("drop_unanchored_finding", filename=review.filename, line=finding.line)
                    continue
                finding.line = snapped

                # Snap the optional range start; keep it only if it stays a real range.
                start_line: int | None = None
                if parsed is not None and finding.end_line is not None:
                    snapped_start = nearest_commentable_line(parsed, finding.end_line)
                    if snapped_start is not None and snapped_start < snapped:
                        finding.end_line = snapped_start
                        start_line = snapped_start
                    else:
                        finding.end_line = None
                else:
                    finding.end_line = None

                sig = finding_signature(review.filename, finding)
                if sig in seen:
                    continue
                seen.add(sig)
                kept.append(finding)
                comments.append(
                    InlineComment(
                        path=review.filename,
                        line=snapped,
                        start_line=start_line,
                        body=format_comment_body(review.filename, finding),
                    )
                )
            posted_reviews.append(
                FileReview(filename=review.filename, summary=review.summary, findings=kept)
            )

        return comments, posted_reviews

    def _summarize(
        self, pr: PullRequestContext, file_reviews: list[FileReview]
    ) -> tuple[str, TokenUsage]:
        lines: list[str] = []
        for fr in file_reviews:
            lines.append(f"### {fr.filename}\n{fr.summary or '(no summary)'}")
            for f in fr.findings:
                lines.append(f"- [{f.severity.value}] {f.title}: {f.body}")
        body = "\n".join(lines) if lines else "No findings."
        return self._llm.summarize_review(pr.title, body)

    def _post(self, pr: PullRequestContext, result: ReviewResult, comments: list[InlineComment]) -> None:
        if comments:
            self._github.post_review(pr.owner, pr.repo, pr.number, pr.head_sha, comments)
        summary_body = format_summary_comment(
            result.summary,
            total_findings=result.total_findings,
            skipped=len(result.skipped_files),
        )
        self._github.upsert_summary_comment(pr.owner, pr.repo, pr.number, summary_body, SUMMARY_MARKER)
