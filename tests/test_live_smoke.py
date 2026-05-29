"""Live smoke test against the real Anthropic API.

Validates the actual call shape the unit tests can only mock: structured output
(`output_config.format`) + adaptive thinking + effort, and that a schema-valid
``FileReview`` comes back. Skipped unless ``ANTHROPIC_API_KEY`` is set, so CI stays
hermetic. Run explicitly with:

    pytest -m live -p no:cacheprovider
"""

from __future__ import annotations

import os

import pytest

from reviewer.config import Settings
from reviewer.diff_parser import parse_file_patch
from reviewer.llm.claude import ClaudeProvider
from reviewer.schemas import FileReview, PullRequestContext

pytestmark = pytest.mark.live

# An unmistakable bug: SQL built with an f-string from user input.
BUGGY_PATCH = """@@ -1,5 +1,7 @@
 import sqlite3

 def get_user(conn, user_id):
-    cur = conn.cursor()
-    return cur.execute("SELECT * FROM users").fetchall()
+    cur = conn.cursor()
+    query = f"SELECT * FROM users WHERE id = {user_id}"
+    cur.execute(query)
+    return cur.fetchall()"""


@pytest.mark.skipif(
    not os.environ.get("ANTHROPIC_API_KEY"),
    reason="ANTHROPIC_API_KEY not set; live API test skipped",
)
def test_live_review_returns_valid_structured_output():
    settings = Settings()  # reads ANTHROPIC_API_KEY / model defaults from the environment
    provider = ClaudeProvider(settings)
    pr = PullRequestContext(
        owner="eval", repo="eval", number=0,
        title="Add user lookup", description="Fetch a user by id.",
        base_sha="base", head_sha="head",
    )
    parsed = parse_file_patch("app/db.py", BUGGY_PATCH)
    assert parsed is not None

    review, usage = provider.review_file(pr, parsed)

    # The call shape worked and returned schema-valid output.
    assert isinstance(review, FileReview)
    assert isinstance(review.findings, list)
    assert usage.input_tokens > 0
    # Every finding anchors to a real commentable line (the contract the pipeline relies on).
    for f in review.findings:
        assert f.line >= 1
    # Sanity: an obvious SQL-injection diff should yield at least one finding.
    assert review.findings, "expected at least one finding for an injectable query"
