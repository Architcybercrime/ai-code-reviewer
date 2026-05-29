import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from reviewer.config import Settings
from reviewer.entrypoints.webhook import create_app, verify_signature

SECRET = "topsecret"


class FakePipeline:
    def __init__(self):
        self.calls = []

    def run(self, owner, repo, number, post=True):
        self.calls.append((owner, repo, number))


def _settings():
    return Settings(ANTHROPIC_API_KEY="k", GITHUB_TOKEN="t", GITHUB_WEBHOOK_SECRET=SECRET)


def _client():
    pipeline = FakePipeline()
    app = create_app(settings=_settings(), pipeline=pipeline)
    return TestClient(app), pipeline


def _sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def test_verify_signature():
    body = b"hello"
    assert verify_signature(SECRET, body, _sign(body))
    assert not verify_signature(SECRET, body, "sha256=deadbeef")
    assert not verify_signature(SECRET, body, None)
    # No secret -> rejected by default (secure), accepted only when explicitly insecure.
    assert not verify_signature("", body, None)
    assert verify_signature("", body, None, allow_insecure=True)


def test_health():
    client, _ = _client()
    assert client.get("/health").json() == {"status": "ok"}


def test_webhook_queues_review_on_pull_request():
    client, pipeline = _client()
    payload = {
        "action": "opened",
        "repository": {"name": "hello", "owner": {"login": "octocat"}},
        "pull_request": {"number": 42},
    }
    body = json.dumps(payload).encode()
    resp = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": _sign(body)},
    )
    assert resp.status_code == 202
    assert pipeline.calls == [("octocat", "hello", 42)]


def test_webhook_rejects_bad_signature():
    client, pipeline = _client()
    body = json.dumps({"action": "opened"}).encode()
    resp = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=bad"},
    )
    assert resp.status_code == 401
    assert pipeline.calls == []


def test_webhook_ignores_non_pr_event():
    client, pipeline = _client()
    body = b"{}"
    resp = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "push", "X-Hub-Signature-256": _sign(body)},
    )
    assert resp.json() == {"status": "ignored"}
    assert pipeline.calls == []


def test_webhook_skips_unreviewable_action():
    client, pipeline = _client()
    body = json.dumps({
        "action": "labeled",
        "repository": {"name": "hello", "owner": {"login": "octocat"}},
        "pull_request": {"number": 42},
    }).encode()
    resp = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": _sign(body)},
    )
    assert resp.json() == {"status": "skipped action"}
    assert pipeline.calls == []


def test_webhook_dedups_redelivery():
    client, pipeline = _client()
    payload = {
        "action": "synchronize",
        "repository": {"name": "hello", "owner": {"login": "octocat"}},
        "pull_request": {"number": 5},
    }
    body = json.dumps(payload).encode()
    headers = {
        "X-GitHub-Event": "pull_request",
        "X-Hub-Signature-256": _sign(body),
        "X-GitHub-Delivery": "abc-123",
    }
    first = client.post("/webhook", content=body, headers=headers)
    second = client.post("/webhook", content=body, headers=headers)

    assert first.status_code == 202
    assert second.json() == {"status": "duplicate"}
    assert pipeline.calls == [("octocat", "hello", 5)]  # only once


def test_webhook_rejects_unsigned_when_no_secret_by_default():
    pipeline = FakePipeline()
    settings = Settings(ANTHROPIC_API_KEY="k", GITHUB_TOKEN="t")  # no secret, not insecure
    client = TestClient(create_app(settings=settings, pipeline=pipeline))
    resp = client.post(
        "/webhook", content=b"{}", headers={"X-GitHub-Event": "pull_request"}
    )
    assert resp.status_code == 401
    assert pipeline.calls == []


def test_webhook_rejects_invalid_repo_slug():
    client, pipeline = _client()
    payload = {
        "action": "opened",
        "repository": {"name": "../evil", "owner": {"login": "octocat"}},
        "pull_request": {"number": 1},
    }
    body = json.dumps(payload).encode()
    resp = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": _sign(body)},
    )
    assert resp.status_code == 400
    assert pipeline.calls == []


class FakeCommentHandler:
    def __init__(self):
        self.calls = []

    def handle(self, owner, repo, number, comment_id):
        self.calls.append((owner, repo, number, comment_id))
        return True


def test_webhook_dispatches_review_comment():
    handler = FakeCommentHandler()
    app = create_app(settings=_settings(), pipeline=FakePipeline(), comment_handler=handler)
    client = TestClient(app)
    payload = {
        "action": "created",
        "repository": {"name": "hello", "owner": {"login": "octocat"}},
        "pull_request": {"number": 42},
        "comment": {"id": 555, "body": "@ai-reviewer explain", "user": {"type": "User"}},
    }
    body = json.dumps(payload).encode()
    resp = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request_review_comment",
                 "X-Hub-Signature-256": _sign(body)},
    )
    assert resp.status_code == 202
    assert handler.calls == [("octocat", "hello", 42, 555)]


def test_webhook_skips_bot_review_comment():
    handler = FakeCommentHandler()
    app = create_app(settings=_settings(), pipeline=FakePipeline(), comment_handler=handler)
    client = TestClient(app)
    payload = {
        "action": "created",
        "repository": {"name": "hello", "owner": {"login": "octocat"}},
        "pull_request": {"number": 42},
        "comment": {"id": 9, "body": "@ai-reviewer", "user": {"type": "Bot"}},
    }
    body = json.dumps(payload).encode()
    resp = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "pull_request_review_comment",
                 "X-Hub-Signature-256": _sign(body)},
    )
    assert resp.json() == {"status": "skipped bot"}
    assert handler.calls == []


def test_webhook_ping():
    client, _ = _client()
    body = b"{}"
    resp = client.post(
        "/webhook",
        content=body,
        headers={"X-GitHub-Event": "ping", "X-Hub-Signature-256": _sign(body)},
    )
    assert resp.json() == {"status": "pong"}
