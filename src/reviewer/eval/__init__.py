"""Offline evaluation harness for the reviewer.

This is the "evaluation" stage of the lifecycle: a curated golden dataset of diffs
with expected findings, a scorer (precision/recall/F1), and a runner that records
the model + prompt version so quality can be tracked across changes.
"""

from .runner import load_cases, render_markdown, run_eval
from .schema import EvalCase, EvalReport, ExpectedFinding
from .scoring import Metrics, score_case

__all__ = [
    "EvalCase",
    "EvalReport",
    "ExpectedFinding",
    "Metrics",
    "load_cases",
    "render_markdown",
    "run_eval",
    "score_case",
]
