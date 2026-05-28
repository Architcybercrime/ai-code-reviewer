"""Run the evaluation harness against the golden dataset.

Usage:
    python -m reviewer.eval --dataset eval/dataset --out eval/reports
"""

from __future__ import annotations

import argparse
import sys

from ..config import get_settings
from ..llm.claude import ClaudeProvider
from ..logging_config import configure_logging, get_logger
from .runner import load_cases, render_markdown, run_eval, write_report

log = get_logger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate the reviewer on the golden dataset.")
    parser.add_argument("--dataset", default="eval/dataset", help="Directory of *.json cases")
    parser.add_argument("--out", default="eval/reports", help="Directory to write reports")
    parser.add_argument(
        "--min-recall", type=float, default=None, help="Fail (exit 1) if recall is below this"
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)

    cases = load_cases(args.dataset)
    if not cases:
        log.error("no_eval_cases", dataset=args.dataset)
        return 2

    provider = ClaudeProvider(settings)
    report = run_eval(cases, provider, model=settings.model)
    json_path, md_path = write_report(report, args.out)

    print(render_markdown(report))
    log.info("eval_done", json=str(json_path), md=str(md_path), f1=report.f1, recall=report.recall)

    if args.min_recall is not None and report.recall < args.min_recall:
        log.error("recall_below_threshold", recall=report.recall, threshold=args.min_recall)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
