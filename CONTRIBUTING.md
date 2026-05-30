# Contributing

Thanks for your interest in improving the AI Code Reviewer.

## Quick setup

```bash
python -m venv .venv && . .venv/Scripts/activate    # or source .venv/bin/activate
pip install -e ".[dev]"
pre-commit install
```

## Before opening a PR

```bash
ruff check src tests          # lint + import order
mypy                          # strict type check
pytest -q                     # unit tests (no network)
```

If you change a prompt template, bump `PROMPT_VERSION` in `src/reviewer/prompts/templates.py`
so the evaluation harness can attribute score changes to your edit. Where reasonable, add a
golden case under `eval/dataset/` for any new bug class you want the reviewer to catch.

## Live API smoke (optional)

Once `ANTHROPIC_API_KEY` is set, you can validate the real call shape:

```bash
ANTHROPIC_API_KEY=sk-ant-... pytest -m live
ANTHROPIC_API_KEY=sk-ant-... python -m reviewer.eval --min-recall 0.7
```

## Coding conventions

- Type everything (strict mypy).
- Prefer pure functions; pass dependencies in (the pipeline is easy to test because
  the GitHub client and LLM provider are injected).
- New configuration goes in `config.py` with a validator and a `REVIEWER_*` env var.
- New repo-side overrides go in `repo_config.py` (`.github/ai-review.yml`).
- New domain models go in `schemas.py` (Pydantic) — the cross-stage contract.

## Reporting issues

Use the issue templates under `.github/ISSUE_TEMPLATE/`. Please include the
PR/repo (or a minimal reproducer), the model/effort used, and any relevant log lines.
