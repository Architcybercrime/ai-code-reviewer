from fakes import FakeLLM
from reviewer.config import Settings
from reviewer.github_client import ChangedFile
from reviewer.pipeline import ReviewPipeline, estimate_tokens
from reviewer.schemas import Category, FileReview, PullRequestContext, ReviewFinding, Severity

PATCH = """@@ -1,2 +1,4 @@
 def divide(a, b):
-    return a / b
+    if b == 0:
+        return None
+    return a / b"""


class FakeGitHub:
    """In-memory GitHub double capturing posted artifacts."""

    def __init__(self, files, existing_bodies=None, repo_config=None, is_draft=False):
        self._files = files
        self._existing = existing_bodies or []
        self._repo_config = repo_config
        self._is_draft = is_draft
        self.posted_comments = None
        self.summary_body = None
        self.check_run = None

    def get_pull(self, owner, repo, number):
        return PullRequestContext(
            owner=owner, repo=repo, number=number, title="t", description="d",
            base_sha="b", head_sha="h", is_draft=self._is_draft,
        )

    def list_files(self, owner, repo, number):
        return self._files

    def list_review_comment_bodies(self, owner, repo, number):
        return self._existing

    def get_file_text(self, owner, repo, path, ref):
        return self._repo_config

    def post_review(self, owner, repo, number, head_sha, comments, body=""):
        self.posted_comments = comments

    def upsert_summary_comment(self, owner, repo, number, body, marker):
        self.summary_body = body

    def create_check_run(self, owner, repo, head_sha, *, name, conclusion, title,
                         summary, annotations):
        self.check_run = {"conclusion": conclusion, "title": title, "annotations": annotations}


def _settings():
    return Settings(ANTHROPIC_API_KEY="k", GITHUB_TOKEN="t")


def _finding(line=2, title="Silent None"):
    return ReviewFinding(
        line=line, severity=Severity.MAJOR, category=Category.BUG,
        title=title, body="Returning None hides the error.",
    )


def test_estimate_tokens():
    assert estimate_tokens("abcd" * 10) == 10


def test_pipeline_posts_inline_and_summary():
    files = [ChangedFile(filename="calc.py", patch=PATCH, status="modified")]
    gh = FakeGitHub(files)
    llm = FakeLLM(reviews={"calc.py": FileReview(filename="calc.py", summary="guards", findings=[_finding()])})
    result = ReviewPipeline(_settings(), gh, llm).run("o", "r", 1)

    assert result.total_findings == 1
    assert gh.posted_comments and gh.posted_comments[0].line == 2
    assert "AI Code Review" in gh.summary_body
    assert llm.reviewed == ["calc.py"]


def test_pipeline_reviews_first_file_before_fanout():
    files = [ChangedFile(filename=f"f{i}.py", patch=PATCH, status="modified") for i in range(4)]
    gh = FakeGitHub(files)
    llm = FakeLLM()
    ReviewPipeline(_settings(), gh, llm).run("o", "r", 1)
    # First (cache-warming) review is the first eligible file; all files reviewed.
    assert llm.reviewed[0] == "f0.py"
    assert set(llm.reviewed) == {"f0.py", "f1.py", "f2.py", "f3.py"}


def test_pipeline_skips_binary_and_filtered():
    files = [
        ChangedFile(filename="logo.png", patch=None, status="added"),
        ChangedFile(filename="poetry.lock", patch=PATCH, status="modified"),
    ]
    gh = FakeGitHub(files)
    llm = FakeLLM()
    result = ReviewPipeline(_settings(), gh, llm).run("o", "r", 1)

    assert "logo.png" in result.skipped_files
    assert "poetry.lock" in result.skipped_files
    assert llm.reviewed == []


def test_pipeline_dedups_existing_findings():
    from reviewer.formatting import format_comment_body

    files = [ChangedFile(filename="calc.py", patch=PATCH, status="modified")]
    finding = _finding()
    existing_body = format_comment_body("calc.py", finding)
    gh = FakeGitHub(files, existing_bodies=[existing_body])
    llm = FakeLLM(reviews={"calc.py": FileReview(filename="calc.py", findings=[finding])})

    result = ReviewPipeline(_settings(), gh, llm).run("o", "r", 1)
    # Finding already posted previously -> no new inline comment.
    assert not gh.posted_comments
    assert result.file_reviews[0].findings == []


def test_pipeline_posts_multiline_comment():
    files = [ChangedFile(filename="calc.py", patch=PATCH, status="modified")]
    # Range over added lines 2..4 -> anchor line=4, start_line=2.
    finding = ReviewFinding(
        line=4, end_line=2, severity=Severity.MAJOR, category=Category.BUG,
        title="Range issue", body="Spans the new block.",
    )
    llm = FakeLLM(reviews={"calc.py": FileReview(filename="calc.py", findings=[finding])})
    gh = FakeGitHub(files)

    ReviewPipeline(_settings(), gh, llm).run("o", "r", 1)
    posted = gh.posted_comments[0]
    assert posted.line == 4
    assert posted.start_line == 2


def test_pipeline_drops_unanchored_findings():
    files = [ChangedFile(filename="calc.py", patch=PATCH, status="modified")]
    # Line 999 is not in the diff and far from any commentable line.
    llm = FakeLLM(reviews={"calc.py": FileReview(filename="calc.py", findings=[_finding(line=999)])})
    gh = FakeGitHub(files)

    result = ReviewPipeline(_settings(), gh, llm).run("o", "r", 1)
    assert result.total_findings == 0


def test_pipeline_posts_check_run_when_enabled():
    files = [ChangedFile(filename="calc.py", patch=PATCH, status="modified")]
    gh = FakeGitHub(files)
    llm = FakeLLM(reviews={"calc.py": FileReview(filename="calc.py", findings=[_finding()])})
    settings = Settings(ANTHROPIC_API_KEY="k", GITHUB_TOKEN="t", post_check_run=True)

    ReviewPipeline(settings, gh, llm).run("o", "r", 1)
    assert gh.check_run is not None
    assert gh.check_run["conclusion"] == "neutral"  # has findings
    assert gh.check_run["annotations"][0]["path"] == "calc.py"


def test_pipeline_check_run_disabled_by_default():
    files = [ChangedFile(filename="calc.py", patch=PATCH, status="modified")]
    gh = FakeGitHub(files)
    llm = FakeLLM(reviews={"calc.py": FileReview(filename="calc.py", findings=[_finding()])})
    ReviewPipeline(_settings(), gh, llm).run("o", "r", 1)
    assert gh.check_run is None


def test_pipeline_skips_draft_pr():
    files = [ChangedFile(filename="calc.py", patch=PATCH, status="modified")]
    gh = FakeGitHub(files, is_draft=True)
    llm = FakeLLM(reviews={"calc.py": FileReview(filename="calc.py", findings=[_finding()])})

    result = ReviewPipeline(_settings(), gh, llm).run("o", "r", 1)
    assert "draft" in result.summary.lower()
    assert llm.reviewed == []
    assert gh.posted_comments is None


def test_pipeline_min_severity_via_settings():
    files = [ChangedFile(filename="calc.py", patch=PATCH, status="modified")]
    # A MINOR finding should be dropped when the threshold is MAJOR.
    minor = ReviewFinding(
        line=2, severity=Severity.MINOR, category=Category.STYLE, title="nit", body="x"
    )
    gh = FakeGitHub(files)
    llm = FakeLLM(reviews={"calc.py": FileReview(filename="calc.py", findings=[minor])})
    settings = Settings(ANTHROPIC_API_KEY="k", GITHUB_TOKEN="t", min_severity="major")

    result = ReviewPipeline(settings, gh, llm).run("o", "r", 1)
    assert result.total_findings == 0


def test_pipeline_repo_config_overrides(monkeypatch):
    files = [ChangedFile(filename="calc.py", patch=PATCH, status="modified")]
    repo_yaml = "min_severity: critical\ninstructions: focus on security\n"
    gh = FakeGitHub(files, repo_config=repo_yaml)
    major = _finding()  # MAJOR -> dropped by a CRITICAL threshold from repo config

    captured = {}

    class CapturingLLM(FakeLLM):
        def review_file(self, pr, parsed):
            captured["instructions"] = pr.extra_instructions
            return super().review_file(pr, parsed)

    llm = CapturingLLM(reviews={"calc.py": FileReview(filename="calc.py", findings=[major])})
    result = ReviewPipeline(_settings(), gh, llm).run("o", "r", 1)

    assert result.total_findings == 0  # repo config raised threshold to critical
    assert captured["instructions"] == "focus on security"
