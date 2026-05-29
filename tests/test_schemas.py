import pytest
from pydantic import ValidationError

from reviewer.schemas import (
    Category,
    FileReview,
    ReviewFinding,
    ReviewResult,
    Severity,
    TokenUsage,
)


def test_finding_requires_positive_line():
    with pytest.raises(ValidationError):
        ReviewFinding(
            line=0,
            severity=Severity.MAJOR,
            category=Category.BUG,
            title="x",
            body="y",
        )


def test_finding_range_normalized_to_last_line_anchor():
    # Model emits start<end; we anchor `line` at the last line, `end_line` at first.
    f = ReviewFinding(line=2, end_line=5, severity=Severity.MAJOR, category=Category.BUG,
                      title="t", body="b")
    assert f.line == 5
    assert f.end_line == 2


def test_finding_single_line_range_drops_end_line():
    f = ReviewFinding(line=5, end_line=5, severity=Severity.MINOR, category=Category.STYLE,
                      title="t", body="b")
    assert f.end_line is None


def test_token_usage_addition():
    a = TokenUsage(input_tokens=10, output_tokens=5, cache_read_tokens=2)
    b = TokenUsage(input_tokens=3, output_tokens=1, cache_creation_tokens=4)
    total = a + b
    assert total.input_tokens == 13
    assert total.output_tokens == 6
    assert total.cache_read_tokens == 2
    assert total.cache_creation_tokens == 4


def test_review_result_flattening():
    result = ReviewResult(
        file_reviews=[
            FileReview(
                filename="a.py",
                findings=[
                    ReviewFinding(
                        line=1,
                        severity=Severity.MINOR,
                        category=Category.STYLE,
                        title="t",
                        body="b",
                    )
                ],
            ),
            FileReview(filename="b.py", findings=[]),
        ]
    )
    assert result.total_findings == 1
    assert result.all_findings[0][0] == "a.py"


def test_file_review_parses_from_json():
    payload = {
        "filename": "x.py",
        "summary": "adds a function",
        "findings": [
            {
                "line": 12,
                "severity": "critical",
                "category": "security",
                "title": "SQL injection",
                "body": "Use parameterized queries.",
                "suggestion": "cursor.execute(q, (uid,))",
            }
        ],
    }
    fr = FileReview.model_validate(payload)
    assert fr.findings[0].severity is Severity.CRITICAL
    assert fr.findings[0].suggestion is not None
