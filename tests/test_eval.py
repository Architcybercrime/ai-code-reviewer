from pathlib import Path

from fakes import FakeLLM
from reviewer.diff_parser import parse_file_patch
from reviewer.eval.runner import load_cases, render_markdown, run_eval
from reviewer.eval.schema import EvalCase, ExpectedFinding
from reviewer.eval.scoring import Metrics, score_case
from reviewer.schemas import Category, FileReview, ReviewFinding, Severity

DATASET = Path("eval/dataset")


def _finding(line, category=Category.SECURITY, severity=Severity.CRITICAL):
    return ReviewFinding(
        line=line, severity=severity, category=category, title="t", body="b"
    )


def test_score_case_matches_within_tolerance():
    expected = [ExpectedFinding(line=5, category=Category.SECURITY, line_tolerance=2)]
    m = score_case(expected, [_finding(6)])
    assert m.matched == 1 and m.extra == 0


def test_score_case_category_must_match():
    expected = [ExpectedFinding(line=5, category=Category.SECURITY)]
    m = score_case(expected, [_finding(5, category=Category.STYLE)])
    assert m.matched == 0


def test_score_case_min_severity():
    expected = [ExpectedFinding(line=5, category=Category.SECURITY, min_severity=Severity.MAJOR)]
    assert score_case(expected, [_finding(5, severity=Severity.MINOR)]).matched == 0
    assert score_case(expected, [_finding(5, severity=Severity.CRITICAL)]).matched == 1


def test_metrics_rates():
    m = Metrics(expected=4, matched=2, extra=2)
    assert m.recall == 0.5
    assert m.precision == 0.5
    assert round(m.f1, 3) == 0.5


def test_dataset_loads_and_lines_are_commentable():
    cases = load_cases(DATASET)
    assert {c.name for c in cases} == {
        "sql_injection",
        "index_out_of_range",
        "hardcoded_secret",
        "clean_formatting",
        "bare_except",
        "js_null_deref",
        "nested_loop_perf",
        "go_error_discarded",
    }
    # Every expected line must be a valid commentable line in its patch — this
    # guards the hand-crafted golden data against drift.
    for case in cases:
        parsed = parse_file_patch(case.filename, case.patch)
        assert parsed is not None
        for exp in case.expected:
            assert exp.line in parsed.commentable_lines, (case.name, exp.line)


def test_run_eval_perfect_and_report():
    case = EvalCase(
        name="sql",
        filename="app/db.py",
        patch="@@ -1,1 +1,2 @@\n x = 1\n+y = run(f\"... {v}\")",
        expected=[ExpectedFinding(line=2, category=Category.SECURITY)],
    )
    llm = FakeLLM(
        reviews={"app/db.py": FileReview(filename="app/db.py", findings=[_finding(2)])}
    )
    report = run_eval([case], llm, model="claude-opus-4-7")
    assert report.recall == 1.0
    assert report.total_matched == 1
    md = render_markdown(report)
    assert "Reviewer Evaluation Report" in md
    assert "claude-opus-4-7" in md
