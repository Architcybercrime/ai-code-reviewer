# AI Code Reviewer

An AI code-review bot that reviews GitHub pull requests with **Claude (Anthropic)**.
It posts inline review comments and a PR summary, runs as a **GitHub Action** *or* a
**FastAPI webhook service**, and ships with an **evaluation harness**, tests, and CI.

> Rebuilt and hardened from the TypeScript `openai-pr-reviewer` reference, with a focus
> on fewer faults, lower token cost, and a full MLOps lifecycle.

[![CI](https://github.com/Architcybercrime/ai-code-reviewer/actions/workflows/ci.yml/badge.svg)](https://github.com/Architcybercrime/ai-code-reviewer/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Architcybercrime/ai-code-reviewer/actions/workflows/codeql.yml/badge.svg)](https://github.com/Architcybercrime/ai-code-reviewer/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](pyproject.toml)

---

## Why this exists

The reference project is a capable PR reviewer, but it has structural weaknesses. This
project keeps the good ideas and fixes the rest:

| Issue in the reference | Fix here |
|---|---|
| Multi-turn "reply OK to confirm" chat chaining (huge token cost, slow) | **One structured request per file**; PR context cached across files |
| `gpt-3.5-turbo` default | **Claude** (Opus 4.7 review model, Haiku summary model) |
| Approval detected via `response.includes('LGTM')` | **Structured JSON output** validated with Pydantic |
| `patch_comment_line` = `begin + diff - 1` (last line of hunk) | **`unidiff` parsing** → exact line→position map, with nearest-line snapping |
| Re-reviews every file on every push | **Incremental review + comment dedup** via signed markers |
| Errors swallowed silently in `Bot.chat` | **Explicit logging**, graceful refusal/invalid-JSON handling, SDK retries |
| No caching, eval, or tests | **Prompt caching, eval harness, 61 tests, CI, Docker** |

---

## Architecture

```
ingest (PR diff)  ->  filter / parse  ->  review (Claude)  ->  aggregate + dedup  ->  post (GitHub)
       |                    |                   |                     |                    |
  github_client       path_filter          llm/claude            formatting          github_client
  (REST via httpx)    diff_parser          prompts (cached,       (signatures)        (inline + summary)
                      (unidiff)            structured output)
```

The same pipeline (`reviewer.pipeline.ReviewPipeline`) backs all three entrypoints
(Action CLI, webhook server, and direct CLI), assembled by `reviewer.service.build_pipeline`.

### MLOps lifecycle mapping

| Stage | Where |
|---|---|
| Config management | `config.py` (pydantic-settings, env/.env) |
| Data ingestion | `github_client.py` (PR diff + files) |
| Preprocessing | `diff_parser.py`, `path_filter.py` (filter, parse, budget) |
| Inference | `llm/claude.py` + `prompts/` (structured output, caching, effort) |
| Evaluation | `eval/` (golden dataset, precision/recall/F1, prompt versioning) |
| Deployment | `action.yml`, `Dockerfile`, FastAPI app |
| Monitoring | `logging_config.py` (structured logs, token/cost counters) |
| CI/CD | `.github/workflows/ci.yml` |

---

## Usage

### Option A — GitHub Action (recommended)

Add `.github/workflows/review.yml` to your repo:

```yaml
name: AI Code Review
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]
permissions:
  contents: read
  pull-requests: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: architagrawal/ai-code-reviewer@main
        with:
          anthropic_api_key: ${{ secrets.ANTHROPIC_API_KEY }}
          effort: high            # low | medium | high | max
          # model: claude-opus-4-7
          # max_files: "60"
```

Add `ANTHROPIC_API_KEY` to your repository secrets. `github_token` defaults to the
workflow token (needs `pull-requests: write`).

### Option B — FastAPI webhook service

```bash
docker build -t ai-code-reviewer .
docker run -p 8000:8000 \
  -e ANTHROPIC_API_KEY=sk-ant-... \
  -e GITHUB_TOKEN=ghp_... \
  -e GITHUB_WEBHOOK_SECRET=your-secret \
  ai-code-reviewer
```

Then register a GitHub webhook pointing at `https://your-host/webhook`, content type
`application/json`, secret = `GITHUB_WEBHOOK_SECRET`, event = *Pull requests*. The
endpoint verifies the HMAC signature, dedups GitHub re-deliveries by delivery id, and
processes the review.

Health check: `GET /health` → `{"status":"ok"}`.

**Durable processing (recommended for production).** By default reviews run in-process
via FastAPI background tasks (lost on restart). Set `REVIEWER_REDIS_URL` to enqueue them
to Redis/RQ instead, and run one or more workers:

```bash
pip install "ai-code-reviewer[redis]"
REVIEWER_REDIS_URL=redis://localhost:6379/0 ai-review-worker
```

The webhook then returns immediately and a worker processes each review — durable across
restarts and horizontally scalable.

The full stack (webhook + Redis + worker) runs with one command via Docker Compose:

```bash
cp .env.example .env   # fill in the secrets
docker compose up --build
```

A prebuilt image is published to GHCR on tagged releases (`ghcr.io/architagrawal/ai-code-reviewer`).

### Option C — Local CLI

```bash
pip install -e .
export ANTHROPIC_API_KEY=sk-ant-...  GITHUB_TOKEN=ghp_...
ai-review --owner octocat --repo hello --pr 42          # post a review
ai-review --owner octocat --repo hello --pr 42 --dry-run  # don't post
```

---

## Configuration

All settings are read from the environment (`.env` supported — see `.env.example`).
Secrets use their conventional names; everything else is prefixed `REVIEWER_`.

| Variable | Default | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | **Required.** Claude API key. |
| `GITHUB_TOKEN` | — | **Required.** Token with `pull-requests: write`. |
| `GITHUB_WEBHOOK_SECRET` | — | Webhook HMAC secret (webhook mode). |
| `REVIEWER_MODEL` | `claude-opus-4-7` | Primary review model. |
| `REVIEWER_SUMMARY_MODEL` | `claude-haiku-4-5` | Model for the PR summary. |
| `REVIEWER_EFFORT` | `high` | Thinking effort: `low`/`medium`/`high`/`max`. |
| `REVIEWER_ENABLE_THINKING` | `true` | Adaptive thinking on the review model. |
| `REVIEWER_MAX_FILES` | `60` | Max files to review (≤0 = no limit). |
| `REVIEWER_MAX_DIFF_TOKENS_PER_FILE` | `12000` | Skip files whose diff exceeds this. |
| `REVIEWER_CONCURRENCY` | `4` | Concurrent file reviews. |
| `REVIEWER_LOG_JSON` | `true` | JSON structured logs. |

---

### Talk to the bot

Reply to any of the bot's review comments and mention it to get a contextual answer:

> @ai-reviewer is there a simpler way to write this?

The bot reconstructs the thread, includes the diff hunk as context, and replies inline.
Works in both the Action (the workflow triggers on `pull_request_review_comment`) and the
webhook deployment.

### Per-repository config (`.github/ai-review.yml`)

A reviewed repo can customize the bot without touching the workflow. The file is read
from the PR's **base** branch (so a PR can't weaken the review of itself):

```yaml
# .github/ai-review.yml
min_severity: major        # drop findings below this severity
max_files: 40
instructions: |
  This is a payments service. Pay extra attention to money rounding,
  idempotency keys, and PII in logs.
path_filters:
  - "src/**/*.py"
  - "!**/migrations/**"
```

Drafts are skipped by default (set `REVIEWER_REVIEW_DRAFTS=true` to review them).

## Evaluation

The eval harness scores the reviewer against a golden dataset of diffs with expected
findings — useful for catching prompt/model regressions.

```bash
python -m reviewer.eval --dataset eval/dataset --out eval/reports --min-recall 0.7
```

It prints a Markdown report (and writes JSON + Markdown to `eval/reports/`), recording
the model and prompt version. `--min-recall` makes it exit non-zero below a threshold,
so it can gate CI.

---

## FAQ

### Reviewing pull requests from forks

By design, GitHub does **not** expose repository secrets (like `ANTHROPIC_API_KEY`) to
workflows triggered by `pull_request` from a forked repository — so the default
`review.yml` will skip the review on fork PRs. To review fork PRs you must use the
`pull_request_target` event, which runs in the **base** repository's context and *does*
have access to secrets:

```yaml
on:
  pull_request_target:
    types: [opened, synchronize, reopened, ready_for_review]
permissions:
  contents: read
  pull-requests: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.head.sha }}   # check out the PR head
      - uses: architagrawal/ai-code-reviewer@main
        with:
          anthropic_api_key: ${{ secrets.ANTHROPIC_API_KEY }}
```

> ⚠️ **Security caveat.** `pull_request_target` exposes your secrets to a workflow
> evaluating untrusted code from the fork. This reviewer only **reads** the diff and
> posts comments via the GitHub API — it does not check out and *execute* the PR's code,
> which keeps the risk low. Do **not** add build/test steps that run the PR's code in the
> same job, and never echo secrets. See GitHub's guidance on
> [`pull_request_target`](https://securitylab.github.com/resources/github-actions-preventing-pwn-requests/).

For the webhook deployment there is no fork-secret restriction — the server holds the
credentials, so fork PRs are reviewed like any other.

## Development

```bash
python -m venv .venv && . .venv/Scripts/activate   # or source .venv/bin/activate
pip install -e ".[dev]"

pre-commit install        # optional: run ruff + mypy on every commit
ruff check src tests      # lint + import order
mypy                      # strict type check
pytest -q                 # fully mocked, no network (live test auto-skips)
pytest --cov              # with coverage
ANTHROPIC_API_KEY=sk-ant-... pytest -m live   # one real API call (validates call shape)
```

Project layout:

```
src/reviewer/
  config.py            settings
  logging_config.py    structured logging
  schemas.py           Pydantic domain models (the cross-stage contract)
  diff_parser.py       unidiff -> hunks + line→position map
  path_filter.py       glob include/exclude
  formatting.py        comment bodies + dedup signatures
  github_client.py     GitHub REST client
  llm/                 provider interface + Claude implementation
  prompts/             versioned templates + annotated-diff renderer
  pipeline.py          orchestration
  service.py           composition root
  entrypoints/         cli.py, webhook.py
  eval/                evaluation harness
eval/dataset/          golden cases
tests/                 pytest suite
action.yml             composite GitHub Action
Dockerfile             webhook server image
```

## License

MIT
