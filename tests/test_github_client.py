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
