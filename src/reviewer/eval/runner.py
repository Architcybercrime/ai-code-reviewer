"""Load the golden dataset, run the reviewer over it, and score the results."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from ..diff_parser import parse_file_patch
from ..llm.base import LLMProvider
from ..prompts import PROMPT_VERSION
from ..schemas import PullRequestContext
from .schema import CaseResult, EvalCase, EvalReport
from .scoring import Metrics, aggregate, score_case


def load_cases(dataset_dir: str | Path) -> list[EvalCase]:
    """Load every ``*.json`` case file in a directory, sorted by name."""
    directory = Path(dataset_dir)
    cases: list[EvalCase] = []
    for path in sorted(directory.glob("*.json")):
        cases.append(EvalCase.model_validate_json(path.read_text(encoding="utf-8")))
    return cases


def _case_context(case: EvalCase) -> PullRequestContext:
    return PullRequestContext(
        owner="eval",
        repo="eval",
        number=0,
        title=case.pr_title or case.name,
        description=case.pr_description,
        base_sha="base",
        head_sha="head",
    )


def run_eval(cases: list[EvalCase], provider: LLMProvider, model: str = "") -> EvalReport:
    """Run the provider over each case and produce a scored report."""
    results: list[CaseResult] = []
    metrics: list[Metrics] = []

    for case in cases:
        parsed = parse_file_patch(case.filename, case.patch)
        findings = []
        if parsed is not None:
            review, _usage = provider.review_file(_case_context(case), parsed)
            findings = review.findings
        m = score_case(case.expected, findings)
        metrics.append(m)
        results.append(
            CaseResult(
                name=case.name,
                expected=m.expected,
                matched=m.matched,
                extra=m.extra,
                precision=round(m.precision, 3),
                recall=round(m.recall, 3),
                f1=round(m.f1, 3),
            )
        )

    agg = aggregate(metrics)
    return EvalReport(
        model=model,
        prompt_version=PROMPT_VERSION,
        timestamp=datetime.now(timezone.utc).isoformat(),
        cases=results,
        precision=round(agg.precision, 3),
        recall=round(agg.recall, 3),
        f1=round(agg.f1, 3),
        total_expected=agg.expected,
        total_matched=agg.matched,
        total_extra=agg.extra,
    )


def render_markdown(report: EvalReport) -> str:
    """Render an EvalReport as a Markdown table for the report file / CI summary."""
    lines = [
        "# Reviewer Evaluation Report",
        "",
        f"- Model: `{report.model or 'n/a'}`",
        f"- Prompt version: `{report.prompt_version}`",
        f"- Timestamp: {report.timestamp}",
        "",
        f"**Aggregate** — precision {report.precision}, recall {report.recall}, "
        f"F1 {report.f1} (matched {report.total_matched}/{report.total_expected}, "
        f"extra {report.total_extra})",
        "",
        "| Case | Expected | Matched | Extra | Precision | Recall | F1 |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in report.cases:
        lines.append(
            f"| {c.name} | {c.expected} | {c.matched} | {c.extra} | "
            f"{c.precision} | {c.recall} | {c.f1} |"
        )
    return "\n".join(lines)


def write_report(report: EvalReport, out_dir: str | Path) -> tuple[Path, Path]:
    """Write JSON + Markdown report files; return their paths."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = report.timestamp.replace(":", "").replace("-", "")[:15]
    json_path = out / f"eval-{stamp}.json"
    md_path = out / f"eval-{stamp}.md"
    json_path.write_text(json.dumps(report.model_dump(), indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path
