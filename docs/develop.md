# Developing Wattsitter

[README](../README.md) · [Contributing](../CONTRIBUTING.md) · [Design](design.md) · [Requirements trace](trace.md)

## Run it

Needs [uv](https://docs.astral.sh/uv/). Tests use a fake plug, so no hardware is needed.

```bash
uv sync                                  # Python 3.12 and the libraries
uv run pytest --no-cov -q                # all tests, fast (about 15 s)
uv run pytest                            # all tests with coverage, as CI runs them
uv run python scripts/dev.py             # the web app with fake plugs, at localhost:8770
uv run python scripts/dev.py --from-hub edge-hub   # the same, on a copy of your hub's data
docker compose up -d --build             # the whole system, as users run it
```

The checks CI runs, in order: `uv run ruff check .`, `uv run ruff format --check .`, `uv run basedpyright`, `uv run pytest`. Coverage must stay at 100%.

## The big picture

Two programs share the hub (ADR-006):

- **The logger** (`logger.py`) reads every plug each minute into `energy.db`. Standard library only, so it keeps running whatever the app does.
- **The app** reads `energy.db` and owns `app.db`. It is two services from one image: `jobs` (the timetable) and `web` (the pages).

One signal's path through the app:

```mermaid
flowchart LR
  R["readings.py<br/>energy.db"] --> S["signals.py<br/>what looks off"]
  S --> J["jobs.py<br/>the timetable"]
  J --> H["agents/housemate.py<br/>look, then decide"]
  H --> O["owner.py + notify.py<br/>a question on the phone"]
  O -- "tap" --> A["actuator.py<br/>the only plug writes"]
```

## Where things live

| Folder or file | What |
|---|---|
| `calc.py`, `goal.py`, `planner.py`, `learn.py`, `policy.py` | Maths and rules. Plain code, no AI |
| `signals.py`, `jobs.py`, `owner.py`, `notify.py` | Find what looks off; run the timetable; reach the owner |
| `agents/` | One module an agent (housemate, setup, planner, review, assistant). `base.py` is the shared loop; `tools.py` the housemate's tools |
| `llm.py`, `trace.py`, `checks.py` | The one door to the model, its records, and the checks on every answer |
| `actuator.py` | The only code that changes a plug |
| `devices/` | Plug adapters: `base.py` is the interface, `tasmota.py` the one kind built |
| `store/` | The only code that runs SQL on `app.db`. One part a subject; `db.py` holds the schema and its upgrades |
| `readings.py` | `energy.db`, read only |
| `web/` | The pages. `deps.py` is what every page needs; `fmt.py` turns numbers and times into words |
| `app.py`, `cli.py` | The two ways in: the web app and the `wattsitter` command |

## Layers

Four layers, top first. A module imports only its own layer or lower. `tests/test_layers.py` checks this, and that there are no import loops.

1. **Ways in:** `app.py`, `cli.py`.
2. **Pages:** `web/`.
3. **AI work:** `jobs.py`, `evals.py`, `agents/`.
4. **Plain code:** everything else. Maths, rules, data, the plugs and the model's door. It never imports an agent.

Each helper lives in one place: words for numbers and times in `web/fmt.py`, the agents' shared loop and words in `agents/base.py`, answer checks in `checks.py`, pricing a kWh in `config.worth`, kWh from readings in `readings.used_kwh`.

## Data

- `app.db` tables and their upgrades: [design/data.md](design/data.md).
- A schema change is a new numbered step in `store/db.py`, with a test that opens an older file.
- The web app opens `app.db` without upgrading it. The jobs and the CLI upgrade it on start.

## Look and feel

- Colours, sizes and spacing come from `design/tokens.json`. `web/static/tokens.css` is made from it: run `uv run python -m wattsitter.web.tokens`, never edit it by hand.
- Every CSS class must be used in a template (`test_ui.py`).
- Check each visual change on a phone (375 px) and a desktop (1440 px), light and dark.
