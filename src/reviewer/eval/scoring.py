"""Scoring: match predicted findings against expected ones and compute metrics."""

from __future__ import annotations

from dataclasses import dataclass

from ..schemas import ReviewFinding, Severity
from .schema import ExpectedFinding

_SEVERITY_RANK = {
    Severity.SUGGESTION: 0,
    Severity.MINOR: 1,
    Severity.MAJOR: 2,
    Severity.CRITICAL: 3,
}


@dataclass
class Metrics:
    expected: int
    matched: int
    extra: int  # predicted findings that matched no expected finding

    @property
    def precision(self) -> float:
        predicted = self.matched + self.extra
        return self.matched / predicted if predicted else 1.0

    @property
    def recall(self) -> float:
        return self.matched / self.expected if self.expected else 1.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) else 0.0


def _matches(expected: ExpectedFinding, finding: ReviewFinding) -> bool:
    if finding.category != expected.category:
        return False
    if abs(finding.line - expected.line) > expected.line_tolerance:
        return False
    return not (
        expected.min_severity is not None
        and _SEVERITY_RANK[finding.severity] < _SEVERITY_RANK[expected.min_severity]
    )


def score_case(expected: list[ExpectedFinding], findings: list[ReviewFinding]) -> Metrics:
    """Greedily match each expected finding to at most one predicted finding."""
    unused = list(findings)
    matched = 0
    for exp in expected:
        for i, finding in enumerate(unused):
            if _matches(exp, finding):
                matched += 1
                unused.pop(i)
                break
    return Metrics(expected=len(expected), matched=matched, extra=len(unused))


def aggregate(metrics: list[Metrics]) -> Metrics:
    """Micro-average: sum the components, then derive the rates."""
    return Metrics(
        expected=sum(m.expected for m in metrics),
        matched=sum(m.matched for m in metrics),
        extra=sum(m.extra for m in metrics),
    )
