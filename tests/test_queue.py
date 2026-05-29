import json

from fastapi.testclient import TestClient

from reviewer.config import Settings
from reviewer.entrypoints.webhook import create_app
from reviewer.queue import build_queue


def test_build_queue_none_without_redis():
    settings = Settings(ANTHROPIC_API_KEY="k", GITHUB_TOKEN="t")
    assert build_queue(settings) is None


class FakeQueue:
    def __init__(self):
        self.enqueued = []

    def enqueue(self, owner, repo, number):
        self.enqueued.append((owner, repo, number))


class FakePipeline:
    def __init__(self):
        self.calls = []

    def run(self, owner, repo, number, post=True):
        self.calls.append((owner, repo, number))


def test_webhook_uses_queue_when_configured():
    # No secret + explicit insecure flag so the unsigned test request is accepted.
    settings = Settings(
        ANTHROPIC_API_KEY="k", GITHUB_TOKEN="t", allow_insecure_webhook=True
    )
    queue = FakeQueue()
    pipeline = FakePipeline()
    app = create_app(settings=settings, pipeline=pipeline, queue=queue)
    client = TestClient(app)

    payload = {
        "action": "opened",
        "repository": {"name": "hello", "owner": {"login": "octocat"}},
        "pull_request": {"number": 7},
    }
    resp = client.post(
        "/webhook", content=json.dumps(payload), headers={"X-GitHub-Event": "pull_request"}
    )
    assert resp.status_code == 202
    # Enqueued to the durable queue, NOT run inline.
    assert queue.enqueued == [("octocat", "hello", 7)]
    assert pipeline.calls == []
