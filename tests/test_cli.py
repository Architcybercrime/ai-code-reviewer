import argparse
import json

import pytest

from reviewer.entrypoints import cli
from reviewer.schemas import ReviewResult, TokenUsage


def _args(**kw):
    base = {"owner": None, "repo": None, "pr": None, "dry_run": False}
    base.update(kw)
    return argparse.Namespace(**base)


def test_resolve_target_from_flags():
    assert cli._resolve_target(_args(owner="o", repo="r", pr=5)) == ("o", "r", 5)


def test_resolve_target_from_env(monkeypatch, tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 11}}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_REPOSITORY", "octocat/hello")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))

    assert cli._resolve_target(_args()) == ("octocat", "hello", 11)


def test_resolve_target_raises_when_unresolvable(monkeypatch):
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    with pytest.raises(SystemExit):
        cli._resolve_target(_args())


def test_pr_number_from_event_number_key(monkeypatch, tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"number": 7}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    assert cli._pr_number_from_event() == 7


def test_write_action_outputs(monkeypatch, tmp_path):
    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    cli._write_action_outputs(findings=3, skipped=1)
    content = out.read_text(encoding="utf-8")
    assert "findings=3" in content
    assert "skipped=1" in content


def test_main_runs_pipeline(monkeypatch, tmp_path):
    class FakePipeline:
        def __init__(self):
            self.kwargs = None

        def run(self, owner, repo, number, post=True):
            self.kwargs = (owner, repo, number, post)
            return ReviewResult(summary="ok", usage=TokenUsage(input_tokens=1))

    fake = FakePipeline()
    monkeypatch.setattr(cli, "build_pipeline", lambda settings: fake)
    monkeypatch.setattr(cli, "get_settings", lambda: object())
    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))

    rc = cli.main(["--owner", "o", "--repo", "r", "--pr", "9", "--dry-run"])
    assert rc == 0
    assert fake.kwargs == ("o", "r", 9, False)  # post=False because dry-run
