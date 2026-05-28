# AI Code Reviewer

An AI code review bot that reviews GitHub pull requests with **Claude (Anthropic)**.
It posts inline review comments and a PR summary, runs either as a **GitHub Action**
or a **FastAPI webhook service**, and ships with an **evaluation harness**, tests, and CI.

> Rebuilt and hardened from the TypeScript `openai-pr-reviewer` reference, with a
> focus on fewer faults, lower token cost, and a full MLOps lifecycle.

## Status

Under active construction. See `pyproject.toml` for the package layout and
[the architecture section](#architecture) below.

## Architecture

```
ingest (PR diff)  ->  filter/parse  ->  review (Claude)  ->  post (GitHub)
        |                  |                  |                   |
   github_client      diff_parser         llm/claude         github_client
                      path_filter         prompts            (inline + summary)
```

Full documentation is added as the implementation lands.
