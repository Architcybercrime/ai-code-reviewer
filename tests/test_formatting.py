from reviewer.formatting import (
    SUMMARY_MARKER,
    extract_finding_signatures,
    finding_signature,
    format_comment_body,
    format_summary_comment,
)
from reviewer.schemas import Category, ReviewFinding, Severity


def _finding(**kw):
    base = {
        "line": 10,
        "severity": Severity.MAJOR,
        "category": Category.BUG,
        "title": "Off by one",
        "body": "Loop runs one extra time.",
    }
    base.update(kw)
    return ReviewFinding(**base)


def test_signature_is_stable_and_path_sensitive():
    f = _finding()
    assert finding_signature("a.py", f) == finding_signature("a.py", f)
    assert finding_signature("a.py", f) != finding_signature("b.py", f)


def test_comment_body_includes_marker_and_suggestion():
    f = _finding(suggestion="for i in range(n):")
    body = format_comment_body("a.py", f)
    assert "[Major] Off by one" in body
    assert "```suggestion" in body
    assert finding_signature("a.py", f) in body


def test_extract_signatures_roundtrip():
    f1, f2 = _finding(), _finding(title="Null deref")
    bodies = [format_comment_body("a.py", f1), format_comment_body("a.py", f2)]
    sigs = extract_finding_signatures(bodies)
    assert finding_signature("a.py", f1) in sigs
    assert finding_signature("a.py", f2) in sigs


def test_summary_comment_has_marker():
    out = format_summary_comment("Looks fine.", total_findings=2, skipped=1)
    assert SUMMARY_MARKER in out
    assert "Found 2 finding(s)." in out
    assert "Skipped 1 file(s)" in out


def test_summary_comment_includes_cost_when_usage_given():
    from reviewer.schemas import TokenUsage

    usage = TokenUsage(input_tokens=1000, output_tokens=500, cache_read_tokens=2000)
    out = format_summary_comment(
        "ok", total_findings=0, skipped=0, usage=usage, model="claude-opus-4-7"
    )
    assert "Tokens:" in out
    assert "est. $" in out
    assert "cached" in out  # cache_read_tokens > 0
