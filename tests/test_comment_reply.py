from fakes import FakeLLM
from reviewer.comment_reply import CommentReplyHandler
from reviewer.config import Settings


def _settings():
    return Settings(ANTHROPIC_API_KEY="k", GITHUB_TOKEN="t")


class FakeGitHub:
    def __init__(self, comment, thread=None):
        self._comment = comment
        self._thread = thread or [comment]
        self.reply = None

    def get_review_comment(self, owner, repo, comment_id):
        return self._comment

    def list_review_comments(self, owner, repo, number):
        return self._thread

    def reply_to_review_comment(self, owner, repo, number, comment_id, body):
        self.reply = (comment_id, body)


def _comment(**kw):
    base = {
        "id": 5,
        "body": "@ai-reviewer why is this wrong?",
        "path": "calc.py",
        "diff_hunk": "@@ -1 +1 @@\n+x = 1",
        "in_reply_to_id": None,
        "user": {"login": "dev", "type": "User"},
        "created_at": "2026-01-01T00:00:00Z",
    }
    base.update(kw)
    return base


def test_replies_when_mentioned():
    gh = FakeGitHub(_comment())
    handler = CommentReplyHandler(_settings(), gh, FakeLLM(reply="Because X."))
    assert handler.handle("o", "r", 1, 5) is True
    assert gh.reply == (5, "Because X.")


def test_no_reply_without_mention():
    gh = FakeGitHub(_comment(body="just a normal comment"))
    handler = CommentReplyHandler(_settings(), gh, FakeLLM())
    assert handler.handle("o", "r", 1, 5) is False
    assert gh.reply is None


def test_skips_bot_author():
    gh = FakeGitHub(_comment(user={"login": "ai-bot", "type": "Bot"}))
    handler = CommentReplyHandler(_settings(), gh, FakeLLM())
    assert handler.handle("o", "r", 1, 5) is False
    assert gh.reply is None


def test_builds_thread_conversation():
    root = _comment(id=1, body="@ai-reviewer thoughts?", created_at="2026-01-01T00:00:00Z")
    reply = _comment(
        id=2, in_reply_to_id=1, body="@ai-reviewer follow-up",
        user={"login": "dev2", "type": "User"}, created_at="2026-01-02T00:00:00Z",
    )

    captured = {}

    class CapturingLLM(FakeLLM):
        def answer_comment(self, filename, diff_hunk, conversation):
            captured["conversation"] = conversation
            return super().answer_comment(filename, diff_hunk, conversation)

    gh = FakeGitHub(reply, thread=[root, reply])
    handler = CommentReplyHandler(_settings(), gh, CapturingLLM())
    handler.handle("o", "r", 1, 2)

    convo = captured["conversation"]
    assert "dev: @ai-reviewer thoughts?" in convo
    assert "dev2: @ai-reviewer follow-up" in convo
    assert convo.index("thoughts?") < convo.index("follow-up")  # oldest first
