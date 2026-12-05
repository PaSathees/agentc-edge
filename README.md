# Wattsitter

[![CI](https://github.com/PaSathees/wattsitter/actions/workflows/ci.yml/badge.svg)](https://github.com/PaSathees/wattsitter/actions/workflows/ci.yml)

Helps a small site meet a monthly carbon goal, starting with a home. The site's carbon comes from the electricity it uses, so plain code watches every smart plug all the time. When something looks off, an AI agent takes a look with what it knows about the home's devices and habits, and asks the owner a short question while it is happening. A person approves every change before it reaches a device.

> Status: in development, running in one home. It watches and asks, plans each week towards the carbon goal, and answers questions; it changes a plug only after the owner's tap, and only a device the owner set to `write` (watch-only mode, on by default, records instead). Words and codes are explained in the [glossary](docs/glossary.md).

## How it works

```mermaid
flowchart LR
  P["Smart plugs<br/>run their own timers"] --> L["Logger"] --> DB[("Database")]
  DB --> S["Signals<br/>code"]
  S -- "signal" --> A["Housemate<br/>AI agent"]
  A -- "question" --> O["Your phone<br/>and inbox"]
  DB --> W["Planner<br/>weekly, to the goal"] -- "plan" --> O
  O -- "your tap" --> X["Actuator<br/>code"] --> P
```

- **AI only when needed:** plain code checks the readings every few minutes. The AI runs only when it finds something, so a quiet day costs nothing.
- **A person decides:** every change is a proposal. Nothing reaches a plug without approval. It starts in watch-only mode: it suggests, but writes nothing.
- **Code does the maths:** kWh, cost and carbon are worked out in code. The AI explains and suggests.
- **Runs at the site:** one old laptop. Only the AI calls leave it, and on iPhone a message id that wakes the ntfy app.

## Quickstart

Needs Tasmota smart plugs on your Wi-Fi and Docker on an always-on computer. Full guide, with the phone: [setup.md](docs/setup.md). To work on the code: [develop.md](docs/develop.md).

```bash
git clone https://github.com/PaSathees/wattsitter.git && cd wattsitter
cp config.example.toml config.toml        # set your site name and time zone
docker compose run --rm jobs find         # finds your plugs: paste the lines into config.toml
cp .env.example .env                      # WATTSITTER_HUB: this box's address (find prints it); your API key if any
docker compose up -d                      # logger, jobs, inbox and ntfy
docker compose exec jobs wattsitter ping      # connect the ntfy app on your phone
```

## Docs

| To | Read |
|---|---|
| Set it up at home, with the phone | [setup.md](docs/setup.md) |
| Use the app and the commands | [usage.md](docs/usage.md) |
| Run it, back it up, fix it | [operations.md](docs/operations.md) |
| Work on the code | [develop.md](docs/develop.md), then [CONTRIBUTING.md](CONTRIBUTING.md) |
| See what it must do, and what proves it | [requirements.md](docs/requirements.md), [trace.md](docs/trace.md) |
| See how it is designed, and why | [design.md](docs/design.md), [decision records](docs/adr/) |
| See how the agents are tested | [evaluation.md](docs/evaluation.md) |
| See what changed | [CHANGELOG.md](CHANGELOG.md) |

## AI use

This project is built with an AI coding assistant, [Claude Code](https://claude.com/claude-code). What each side does:

- **Me:** the problem and the requirements, every design decision and its trade-offs (the [decision records](docs/adr/)), checks on real data, and the review and merge of every change.
- **Claude Code:** most of the code and tests, and first drafts of the docs, from a brief I agree first.
- **Every change, whoever wrote it:** tests written first and seen failing, the code broken on purpose once to prove the tests catch it, lint, type and secret checks, CI on a clean copy, and a review before merge.

Commits from 2026-11-21 on say so with an `Assisted-by:` line, in the Linux kernel's format (`Assisted-by: Claude:claude-opus-5-5`). Earlier commits were built the same way but don't carry the line.

## Limits

- Home smart plugs are not industrial data. Industrial protocols and the grid are simulated where used.
- A personal project. Not linked to CEB, PUCSL or SLSEA.
- The tariff in `config.example.toml` uses fake rates. Check your own bill.
- It can switch real plugs. Use it at your own risk. Never put it on medical, safety or fire-risk loads.
- Carbon figures are estimates from a published grid factor, not a certified report.

## License

Apache-2.0. See [LICENSE](LICENSE).
