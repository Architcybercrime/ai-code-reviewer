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
from .repo_config import REPO_CONFIG_PATH, RepoConfig, load_repo_config
from .schemas import (
    FileReview,
    ParsedFile,
    PullRequestContext,
    ReviewFinding,
    ReviewResult,
    Severity,
    TokenUsage,
    severity_at_least,
)

log = get_logger(__name__)

# Map finding severity to GitHub Check Run annotation levels.
_ANNOTATION_LEVEL: dict[Severity, str] = {
    Severity.CRITICAL: "failure",
    Severity.MAJOR: "failure",
    Severity.MINOR: "warning",
    Severity.SUGGESTION: "notice",
}


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 chars/token) to budget per-file diff size."""
    return len(text) // 4


class ReviewPipeline:
    def __init__(self, settings: Settings, github: GitHubClient, llm: LLMProvider) -> None:
        self._settings = settings
        self._github = github
        self._llm = llm

    def run(self, owner: str, repo: str, number: int, *, post: bool = True) -> ReviewResult:
        pr = self._github.get_pull(owner, repo, number)

        if pr.is_draft and not self._settings.review_drafts:
            log.info("skip_draft_pr", owner=owner, repo=repo, number=number)
            return ReviewResult(summary="Skipped: pull request is a draft.")

        # Resolve effective configuration: defaults from Settings, overridden by the
        # repo's .github/ai-review.yml (read off the base ref so a PR can't weaken its
        # own review).
        path_filter, max_files, min_severity, instructions = self._resolve_config(pr)
        pr.extra_instructions = instructions

        files = self._github.list_files(owner, repo, number)
        log.info("review_started", owner=owner, repo=repo, number=number, files=len(files))

        parsed_files, skipped = self._select_files(files, path_filter, max_files)

        if not parsed_files:
            result = ReviewResult(summary="No reviewable changes found.", skipped_files=skipped)
            if post:
                self._post(pr, result, comments=[])
            return result

        file_reviews, usage = self._review_concurrently(pr, parsed_files)

        if min_severity is not None:
            file_reviews = self._apply_severity_threshold(file_reviews, min_severity)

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

    # -- config ------------------------------------------------------------

    def _resolve_config(
        self, pr: PullRequestContext
    ) -> tuple[PathFilter, int, Severity | None, str]:
        """Merge Settings defaults with the repo's .github/ai-review.yml (base ref)."""
        repo_cfg = RepoConfig()
        if self._settings.use_repo_config:
            try:
                text = self._github.get_file_text(
                    pr.owner, pr.repo, REPO_CONFIG_PATH, pr.base_sha
                )
                repo_cfg = load_repo_config(text)
            except Exception as exc:  # config is best-effort; never block a review
                log.warning("repo_config_fetch_failed", error=str(exc))

        path_filters = repo_cfg.path_filters or self._settings.path_filters
        max_files = repo_cfg.max_files if repo_cfg.max_files is not None else self._settings.max_files
        min_sev_str = repo_cfg.min_severity or self._settings.min_severity
        min_severity = Severity(min_sev_str) if min_sev_str else None
        instructions = repo_cfg.instructions or ""
        return PathFilter(path_filters), max_files, min_severity, instructions

    def _apply_severity_threshold(
        self, file_reviews: list[FileReview], threshold: Severity
    ) -> list[FileReview]:
        out: list[FileReview] = []
        for fr in file_reviews:
            kept = [f for f in fr.findings if severity_at_least(f.severity, threshold)]
            out.append(FileReview(filename=fr.filename, summary=fr.summary, findings=kept))
        return out

    # -- stages ------------------------------------------------------------

    def _select_files(
        self, files: list[ChangedFile], path_filter: PathFilter, max_files: int
    ) -> tuple[list[ParsedFile], list[str]]:
        parsed_files: list[ParsedFile] = []
        skipped: list[str] = [f.filename for f in files if not path_filter.check(f.filename)]
        eligible = [f for f in files if path_filter.check(f.filename)]

        if max_files > 0 and len(eligible) > max_files:
            log.warning("too_many_files", eligible=len(eligible), max_files=max_files)
            skipped.extend(f.filename for f in eligible[max_files:])
            eligible = eligible[:max_files]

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
            usage=result.usage,
            model=self._settings.model,
        )
        self._github.upsert_summary_comment(pr.owner, pr.repo, pr.number, summary_body, SUMMARY_MARKER)
        if self._settings.post_check_run:
            self._post_check_run(pr, result)

    def _post_check_run(self, pr: PullRequestContext, result: ReviewResult) -> None:
        annotations = [
            {
                "path": filename,
                "start_line": finding.end_line or finding.line,
                "end_line": finding.line,
                "annotation_level": _ANNOTATION_LEVEL[finding.severity],
                "title": finding.title[:255],
                "message": finding.body[:64000],
            }
            for filename, finding in result.all_findings
        ]
        conclusion = "neutral" if result.total_findings else "success"
        title = (
            f"{result.total_findings} finding(s)" if result.total_findings else "No issues found"
        )
        try:
            self._github.create_check_run(
                pr.owner, pr.repo, pr.head_sha,
                name=self._settings.check_run_name,
                conclusion=conclusion,
                title=title,
                summary=result.summary or "AI code review complete.",
                annotations=annotations,
            )
        except Exception as exc:  # check run is advisory; never fail the review on it
            log.warning("check_run_failed", error=str(exc))
