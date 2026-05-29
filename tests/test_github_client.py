import json

import httpx
import pytest

from reviewer.github_client import GitHubClient, GitHubError, InlineComment


def make_client(handler):
    transport = httpx.MockTransport(handler)
    http = httpx.Client(transport=transport, base_url="https://api.github.com")
    return GitHubClient("tok", client=http)


def test_get_pull():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(
            200,
            json={
                "title": "My PR",
                "body": "desc",
                "base": {"sha": "base1"},
                "head": {"sha": "head1"},
            },
        )

    pr = make_client(handler).get_pull("o", "r", 3)
    assert pr.title == "My PR"
    assert pr.head_sha == "head1"
    assert pr.number == 3


def test_list_files_paginates():
    page1 = [{"filename": f"f{i}.py", "patch": "@@", "status": "modified"} for i in range(100)]
    page2 = [{"filename": "last.py", "patch": "@@", "status": "added"}]

    def handler(request):
        page = request.url.params.get("page")
        return httpx.Response(200, json=page1 if page == "1" else page2)

    files = make_client(handler).list_files("o", "r", 3)
    assert len(files) == 101
    assert files[-1].status == "added"


def test_post_review_builds_line_side_payload():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={})

    client = make_client(handler)
    client.post_review(
        "o", "r", 3, "head1",
        comments=[InlineComment(path="a.py", line=12, body="bug")],
        body="summary",
    )
    payload = captured["body"]
    assert payload["commit_id"] == "head1"
    assert payload["comments"][0] == {"path": "a.py", "line": 12, "side": "RIGHT", "body": "bug"}


def test_post_review_multiline_payload():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={})

    client = make_client(handler)
    client.post_review(
        "o", "r", 3, "head1",
        comments=[InlineComment(path="a.py", line=8, start_line=4, body="range bug")],
    )
    comment = captured["body"]["comments"][0]
    assert comment["line"] == 8
    assert comment["start_line"] == 4
    assert comment["start_side"] == "RIGHT"


def test_post_review_noop_when_empty():
    def handler(request):  # pragma: no cover - should never be called
        raise AssertionError("should not POST")

    make_client(handler).post_review("o", "r", 3, "head1", comments=[], body="")


def test_upsert_summary_creates_when_absent():
    calls = []

    def handler(request):
        calls.append((request.method, str(request.url)))
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(201, json={"id": 1})

    make_client(handler).upsert_summary_comment("o", "r", 3, "body", "MARK")
    assert any(m == "POST" for m, _ in calls)


def test_upsert_summary_updates_when_present():
    calls = []

    def handler(request):
        calls.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json=[{"id": 99, "body": "old MARK here"}])
        return httpx.Response(200, json={"id": 99})

    make_client(handler).upsert_summary_comment("o", "r", 3, "new", "MARK")
    assert "PATCH" in calls


def test_error_raised_on_4xx():
    def handler(request):
        return httpx.Response(404, text="not found")

    with pytest.raises(GitHubError):
        make_client(handler).get_pull("o", "r", 3)


def test_post_review_falls_back_to_individual_on_422():
    individual_posts = []

    def handler(request):
        url = str(request.url)
        if url.endswith("/reviews"):
            return httpx.Response(422, text="line must be part of the diff")
        # Individual comment endpoint: reject the second one, accept the rest.
        body = json.loads(request.content)
        individual_posts.append(body)
        if body["line"] == 99:
            return httpx.Response(422, text="bad line")
        return httpx.Response(201, json={"id": 1})

    client = make_client(handler)
    client.post_review(
        "o", "r", 3, "head1",
        comments=[
            InlineComment(path="a.py", line=10, body="ok"),
            InlineComment(path="a.py", line=99, body="bad line"),
        ],
    )
    # Both attempted individually; the bad one is skipped, not fatal.
    assert len(individual_posts) == 2
    assert all(p["commit_id"] == "head1" for p in individual_posts)


def test_get_file_text_returns_none_on_404():
    def handler(request):
        return httpx.Response(404, text="missing")

    assert make_client(handler).get_file_text("o", "r", ".github/ai-review.yml", "base") is None


def test_get_file_text_returns_raw():
    def handler(request):
        assert request.headers["Accept"] == "application/vnd.github.raw+json"
        return httpx.Response(200, text="min_severity: major")

    text = make_client(handler).get_file_text("o", "r", ".github/ai-review.yml", "base")
    assert text == "min_severity: major"


def test_create_check_run_caps_annotations():
    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={"id": 1})

    annotations = [
        {"path": "a.py", "start_line": i, "end_line": i, "annotation_level": "warning",
         "title": "t", "message": "m"}
        for i in range(60)
    ]
    make_client(handler).create_check_run(
        "o", "r", "sha", name="AI Review", conclusion="neutral",
        title="t", summary="s", annotations=annotations,
    )
    body = captured["body"]
    assert body["status"] == "completed"
    assert body["conclusion"] == "neutral"
    assert len(body["output"]["annotations"]) == 50  # GitHub's cap


def test_reply_to_review_comment():
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(201, json={"id": 2})

    make_client(handler).reply_to_review_comment("o", "r", 3, 7, "my reply")
    assert captured["url"].endswith("/pulls/3/comments/7/replies")
    assert captured["body"] == {"body": "my reply"}
