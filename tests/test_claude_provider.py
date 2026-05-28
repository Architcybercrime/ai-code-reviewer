from fakes import FakeAnthropic, FakeBlock, FakeResponse, FakeUsage, make_json_response
from reviewer.diff_parser import parse_file_patch
from reviewer.llm.claude import ClaudeProvider, _model_supports_advanced, _sanitize_schema
from reviewer.prompts import render_annotated_diff
from reviewer.schemas import FileReview

PATCH = """@@ -1,2 +1,4 @@
 def divide(a, b):
-    return a / b
+    if b == 0:
+        return None
+    return a / b"""


def test_sanitize_schema_strict_objects():
    schema = _sanitize_schema(FileReview.model_json_schema())

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"].keys())
            assert "minLength" not in node
            assert "default" not in node
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)


def test_model_supports_advanced():
    assert _model_supports_advanced("claude-opus-4-7")
    assert _model_supports_advanced("claude-sonnet-4-6")
    assert not _model_supports_advanced("claude-haiku-4-5")


def test_review_file_parses_structured_output(settings, pr_context):
    payload = (
        '{"filename": "calc.py", "summary": "guards divide by zero", '
        '"findings": [{"line": 2, "severity": "minor", "category": "bug", '
        '"title": "Silent None", "body": "Returning None hides errors.", "suggestion": null}]}'
    )
    client = FakeAnthropic([make_json_response(payload, input_tokens=100, cache_read_input_tokens=50)])
    provider = ClaudeProvider(settings, client=client)
    parsed = parse_file_patch("calc.py", PATCH)

    review, usage = provider.review_file(pr_context, parsed)

    assert review.filename == "calc.py"
    assert len(review.findings) == 1
    assert review.findings[0].line == 2
    assert usage.input_tokens == 100
    assert usage.cache_read_tokens == 50


def test_review_file_sends_effort_and_thinking_for_opus(settings, pr_context):
    client = FakeAnthropic([make_json_response('{"filename":"calc.py","summary":"","findings":[]}')])
    provider = ClaudeProvider(settings, client=client)
    parsed = parse_file_patch("calc.py", PATCH)

    provider.review_file(pr_context, parsed)

    call = client.messages.calls[0]
    assert call["output_config"]["effort"] == "high"
    assert call["thinking"] == {"type": "adaptive"}
    # System prompt must carry a cache breakpoint.
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_review_file_omits_advanced_params_for_haiku(settings, pr_context):
    settings.model = "claude-haiku-4-5"
    client = FakeAnthropic([make_json_response('{"filename":"calc.py","summary":"","findings":[]}')])
    provider = ClaudeProvider(settings, client=client)
    parsed = parse_file_patch("calc.py", PATCH)

    provider.review_file(pr_context, parsed)

    call = client.messages.calls[0]
    assert "effort" not in call["output_config"]
    assert "thinking" not in call


def test_review_file_handles_refusal(settings, pr_context):
    client = FakeAnthropic([FakeResponse(content=[], stop_reason="refusal", usage=FakeUsage())])
    provider = ClaudeProvider(settings, client=client)
    parsed = parse_file_patch("calc.py", PATCH)

    review, _ = provider.review_file(pr_context, parsed)
    assert review.findings == []


def test_review_file_handles_invalid_json(settings, pr_context):
    client = FakeAnthropic([FakeResponse(content=[FakeBlock("text", "not json")])])
    provider = ClaudeProvider(settings, client=client)
    parsed = parse_file_patch("calc.py", PATCH)

    review, _ = provider.review_file(pr_context, parsed)
    assert review.findings == []


def test_review_file_retries_on_truncation(settings, pr_context):
    truncated = FakeResponse(content=[FakeBlock("text", '{"filename":"calc.py"')],
                             stop_reason="max_tokens", usage=FakeUsage(output_tokens=8192))
    good = make_json_response('{"filename":"calc.py","summary":"ok","findings":[]}',
                              output_tokens=20)
    client = FakeAnthropic([truncated, good])
    provider = ClaudeProvider(settings, client=client)
    parsed = parse_file_patch("calc.py", PATCH)

    review, usage = provider.review_file(pr_context, parsed)

    assert len(client.messages.calls) == 2
    # Second attempt used a larger budget than the first.
    assert client.messages.calls[1]["max_tokens"] > client.messages.calls[0]["max_tokens"]
    # Usage is accumulated across both attempts.
    assert usage.output_tokens == 8192 + 20
    assert review.filename == "calc.py"


def test_review_file_gives_up_after_second_truncation(settings, pr_context):
    def trunc():
        return FakeResponse(content=[FakeBlock("text", "{")], stop_reason="max_tokens")

    client = FakeAnthropic([trunc(), trunc()])
    provider = ClaudeProvider(settings, client=client)
    parsed = parse_file_patch("calc.py", PATCH)

    review, _ = provider.review_file(pr_context, parsed)
    assert review.findings == []
    assert len(client.messages.calls) == 2


def test_count_tokens(settings, pr_context):
    client = FakeAnthropic([], token_count=1234)
    provider = ClaudeProvider(settings, client=client)
    parsed = parse_file_patch("calc.py", PATCH)
    assert provider.count_tokens(pr_context, parsed) == 1234


def test_summarize_review(settings):
    client = FakeAnthropic([make_json_response("## Summary\nLooks good.")])
    provider = ClaudeProvider(settings, client=client)
    summary, _usage = provider.summarize_review("My PR", "file: ok")
    assert "Looks good." in summary


def test_render_annotated_diff_has_line_numbers():
    parsed = parse_file_patch("calc.py", PATCH)
    rendered = render_annotated_diff(parsed)
    assert "@@ -1,2 +1,4 @@" in rendered
    # Added line 2 should be annotated with its new line number.
    assert any(line.strip().startswith("2 +") for line in rendered.splitlines())
