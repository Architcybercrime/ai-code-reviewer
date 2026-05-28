from reviewer.diff_parser import nearest_commentable_line, parse_file_patch

SAMPLE_PATCH = """@@ -1,4 +1,5 @@
 def add(a, b):
-    return a + b
+    result = a + b
+    return result

 def sub(a, b):"""


def test_parse_basic_patch():
    pf = parse_file_patch("calc.py", SAMPLE_PATCH, status="modified")
    assert pf is not None
    assert pf.filename == "calc.py"
    assert pf.is_binary is False
    assert len(pf.hunks) == 1

    hunk = pf.hunks[0]
    assert hunk.new_start == 1
    # The two added lines are commentable.
    assert 2 in pf.commentable_lines  # result = a + b
    assert 3 in pf.commentable_lines  # return result


def test_added_lines_have_new_lineno():
    pf = parse_file_patch("calc.py", SAMPLE_PATCH, status="modified")
    added = [ln for h in pf.hunks for ln in h.lines if ln.is_added]
    assert [ln.content for ln in added] == ["    result = a + b", "    return result"]
    assert all(ln.new_lineno is not None for ln in added)


def test_binary_file_returns_binary_parsedfile():
    pf = parse_file_patch("logo.png", None, status="modified")
    assert pf is not None
    assert pf.is_binary is True
    assert pf.hunks == []


def test_empty_patch_returns_none():
    assert parse_file_patch("x.py", "", status="modified") is None


def test_nearest_commentable_line_snaps_within_window():
    pf = parse_file_patch("calc.py", SAMPLE_PATCH, status="modified")
    # Exact hit.
    assert nearest_commentable_line(pf, 2) == 2
    # One off snaps to nearest commentable line.
    assert nearest_commentable_line(pf, 4) in pf.commentable_lines
    # Far away -> dropped.
    assert nearest_commentable_line(pf, 999) is None


def test_unified_diff_roundtrips_header():
    pf = parse_file_patch("calc.py", SAMPLE_PATCH, status="modified")
    text = pf.unified_diff()
    assert text.startswith("@@ -1,4 +1,5 @@")
    assert "+    result = a + b" in text
