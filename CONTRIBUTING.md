# Contributing

Read [develop.md](docs/develop.md) first: how to run it, the big picture and the layers. The rules every change keeps are in [AGENTS.md](AGENTS.md). The method behind the docs: [process.md](docs/process.md).

## How a change is made

1. **A short brief.** The goal, the requirement it serves (FR or NFR in [requirements.md](docs/requirements.md)), the files, the tests, and what "done" means.
2. **A branch.** One change at a time.
3. **Tests first.** Write them from the requirement. Run them and see them fail.
4. **Then the code.** Small, plain, in the right layer. Run the tests and see them pass.
5. **Break it once.** Change the code on purpose and check a test fails. Then put it back. This proves the tests can catch a mistake.
6. **Check it on real data,** read only, where it touches readings or plugs.
7. **Update the docs in the same change.** The trace table ([trace.md](docs/trace.md)) if a requirement moved; the CHANGELOG; any doc whose words are now wrong.
8. **The checks,** on a clean copy (so nothing local hides a problem):

```bash
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
uv run pytest
```

   Plus a search for secrets in the files you changed. Nothing in `.env`, `config.toml` or `data/` is ever committed.

9. **A pull request,** squash-merged after review and green CI.

## A visual change

Check it on a phone (375 px wide) and a desktop (1440 px), in light and dark, before the pull request.

## Commit messages

- Plain words: what changed and why. Short lines.
- Name the requirement or decision it serves (for example FR-21, ADR-006).
- Work done with an AI assistant ends with a trailer in the Linux kernel's format: `Assisted-by: Claude:<model-id>`.

## Writing

Docs, comments, commits and messages to the owner use plain, easy English: simple words, short sentences, one idea per sentence. Explain a code or ID the first time it appears, or link the [glossary](docs/glossary.md). No em dashes.
