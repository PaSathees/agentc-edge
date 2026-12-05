# Rules for every change

For people and AI coding agents alike. They keep the project easy to read and easy to keep. A change that breaks one needs a reason in its pull request. Start with [develop.md](docs/develop.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Shape

- [ ] **Layers hold.** Ways in, pages, AI work, plain code: import only your own layer or lower. No import loops. (`test_layers.py`)
- [ ] **One place for each thing.** Words for numbers and times: `web/fmt.py`. The agents' loop and shared words: `agents/base.py`. Checks on model answers: `checks.py`. Pricing a kWh: `config.worth`. kWh from readings: `readings.used_kwh`. Search before you write a helper.
- [ ] **SQL on app.db only in `store/`,** one part a subject. Callers use `store.name`, never a part. (`test_layers.py`)
- [ ] **energy.db is read only** for the app (`readings.py`). Only the logger writes it.
- [ ] **Plugs change only through `actuator.py`,** after the owner's tap, with its checks.
- [ ] **Model calls only through `llm.py`,** and every run is traced.
- [ ] **Maths in code, never by the model.** The model explains and asks.

## Data

- [ ] A schema change is a new numbered step in `store/db.py` that upgrades an older file once, with a test that opens an older file.
- [ ] Never rename a stored key without that step. Old names stay only in history (CHANGELOG, ADRs, migrations).

## Tests

- [ ] Tests first, seen failing; break the code once to prove they bite.
- [ ] Coverage stays at 100%. A line that cannot be tested says why in its `pragma: no cover`.
- [ ] Test names say the behaviour in plain words: `test_a_lost_write_puts_the_old_timers_back`.
- [ ] Test files are named for what they cover, not for a slice or a ticket.
- [ ] A requirement that changes updates its row in [trace.md](docs/trace.md). (`test_trace_table.py`)
- [ ] Live model runs cost money: only when a prompt, tool or model changes, and only with the owner's OK.

## Look and feel

- [ ] Colours, sizes and spacing come from `design/tokens.json`. Never edit `web/static/tokens.css` by hand.
- [ ] Every CSS class is used. (`test_ui.py`)
- [ ] Checked on phone and desktop, light and dark.

## Words

- [ ] Plain, easy English everywhere: short sentences, one idea each. No em dashes.
- [ ] The owner never sees system words, such as "access: write", "the Planner" or "the card". (`agents/base.py`, `SYSTEM_TERMS`)
- [ ] It is "watch-only mode", not "shadow mode", in code and docs.

## Safety

- [ ] No secrets, addresses or personal data in the repo or in prompts. (`test_llm.py`, `test_security.py`)
- [ ] Every form post carries a signed token for its purpose. A new page sends the security headers.
- [ ] Deploys, pushes, hub changes and live model runs need the owner's OK.
