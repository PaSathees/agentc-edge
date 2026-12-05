# Data

> Schema 22 (December 2026). Each change has a step in `store/db.py` that brings an older file up to date once.

[Design overview](../design.md)

Two SQLite files on the hub's SSD, copied to an SD card every night. `energy.db` holds the readings and belongs to the logger. `app.db` holds everything the app knows: plugs, cards, signals, questions, plans, chats and the audit trail. Times are stored in UTC; profiles and timers use the site's local time.

Only `src/wattsitter/store/` runs SQL on app.db (ADR-006). It has one part a subject: `db` (schema and upgrades), `plugs` (plugs, timers, cards, habits, settings, groups), `events` (signals, questions, audit), `chats` (model calls, chats, traces), `plans` (writes that can be undone, weekly plans), `notices`. Callers use `store.name` and never import a part.

```mermaid
erDiagram
  plugs ||--o{ timers : ""
  plugs ||--o{ profiles : ""
  plugs ||--o| cards : ""
  plugs ||--o{ habits : ""
  events ||--o{ questions : ""
  plans ||--o{ plan_items : ""
  chats ||--o{ chat_turns : ""
  traces ||--o{ steps : ""
  steps }o--o| llm_calls : ""
```

## energy.db (logger)

| Table | Holds |
|---|---|
| `readings` | One row per plug per minute: `ts_utc`, `plug` (name), power, apparent and reactive power, power factor, voltage, current, kWh counter, `error` when the read failed. Exists and runs today |
| `readings_15m` | 15-minute averages, added by the logger's daily rollup |

Retention: raw minutes for 30 days; then the daily rollup writes 15-minute rows and moves the raw rows to a monthly compressed CSV on the SSD, kept for forecast work (NFR-08 storage). The logger re-reads `config.toml` when the file changes, so a new plug needs no restart.

## app.db (app)

Every table also has `site_id`.

| Table | Holds | Notes |
|---|---|---|
| `sites` | Name, time zone | |
| `plugs` | MAC (key), name, IP, first and last seen | Name links to `readings.plug`; IP may change |
| `timers` | Plug, slot 1 to 16, the Tasmota fields, source (import, actuator, owner), read at | Last read from the plug, not a plan |
| `profiles` | Plug, hour of week (0 to 167), median W, share of time on, days used | Rebuilt daily |
| `thresholds` | Plug, name, value, why | Values learned from each plug's readings, e.g. its standby level |
| `events` | Kind, plug, start, facts, status (new, done, skipped, parked), tries, dedupe key | Dedupe key: plug + kind + day. Skipped: code needed no look (a habit, or drift not a pattern yet) |
| `cards` | Plug, kind, room, what is plugged in, notes, must run, why each timer is set | The house model's card (FR-30) |
| `automations` | Plug, auto-off seconds, plug rules | Read with the timers |
| `habits` | Plug, text, days, start, end, source (tap, chat, setup), ended, matched (signals it explained, schema 16) | A habit that covers a signal stops the look (FR-33) and counts one more match |
| `plan_items` | Plan, plug, change, why, saving words, ready, was, becomes, status, reason, wh (Wh a month it saves, schema 17), draws (the watts behind it, in words) | The Plan page's fixes; LKR and kg are wh times the config rates, so the page adds up |
| `chats` | Kind (setup, review, assistant), plug, status, draft, reads, plan and item | Setup: its plug. Assistant: the device the Ask chat is about (UI v2 S5), else none |
| `chat_turns` | Chat, role (owner, agent), text, time, steps (the tools the agent used, schema 18), run_id (its run in `llm_calls`; empty when code wrote it) | Each answer shows "checked N things" and links its run. A Why? answer has run `event:N`: the Housemate's |
| `questions` | Event, plug, ask or propose, text, choices, status (open, answered, expired), when it may reach the owner, the answer | Quiet hours and the daily limit set "when" (FR-36). Expires 12 h after it is due |
| `audit` | Time, actor (code, agent, owner), action, reference, detail | Append only; the history page reads it |
| `llm_calls` | Run, agent, model, prompt version, prompt, output, tokens, USD, latency | Trace and budget; the Activity page (UI v2 S3b-4) groups calls by run and finds AI outages (2 or more failed calls in a row) |
| `traces` | Run id, agent, cause (what started it), outcome, repeats (the run a skipped run repeats), time, ms (schema 19) | One row a run try (ADR-012); the run page's chips and time. Deleted after `[llm] trace_days` (30) |
| `steps` | Trace, order, kind (trigger, model, tool, check, send, skip), name, start in ms from the run's start, ms, call_id (its `llm_calls` row), status (ok, error, blocked), short input and output | The run page's step bars. Short = addresses and secrets hidden, cut at 400 characters |
| `notices` | Time it reaches the owner, kind (ask, alert, plan, note), agent (its animal), device, title, text, link, ref (question:N, audit:N, plan:WEEK, outage:KEY; one a site), phone ("" not yet, sent, app), read (schema 20) | The bell and the Notifications page (S6b). A question and a note write theirs in the same transaction; answered, expired or closed questions are read. Deleted after `[llm] trace_days` |
| `settings` | When each job last ran; the owner's settings: watch-only mode (`watch_only`, on until set off; `shadow` before schema 22), quiet hours (`quiet`), push kinds (`push:ask`, `push:alert`, `push:note`), watch-only end day (`watch_only_until`), monthly goal (`goal_kg`) | Key and value. None of the owner's settings can widen access (ADR-011) |
| `groups` | Name, position | The owner's groups on Devices (UI v2 S3b-2). The first open makes them from the cards' rooms, then Other |
| `group_plugs` | Plug (key), group, position | One row a plug, so a device is in one group only |

Version 1 also had `devices`, `placements`, `rules`, `weather`, `factors`, `goals`, `proposals` and `writes`. They were never used by version 2 and were dropped in Phase 3d (schema 8); Phase 4 adds back what the Actuator needs. Device names, access and rules live in `config.toml`; the grid factor too.

## Proposal contract (FR-14, version 1)

```json
{
  "id": "p-0142", "version": 1, "source": "responder", "event_id": "e-0388",
  "device": "Desk 2",
  "changes": [{"slot": 9, "action": "off", "time": "01:30", "days": "SMTWTFS"}],
  "reason": "Desk 2 stayed on until 06:00 on 2 of the last 11 nights; on other nights it is off by 01:00.",
  "savings_week": {"kwh": 0.06, "lkr": 3, "kgco2e": 0.03},
  "factors": ["grid-2025", "tariff-2026-11"],
  "evidence": ["2 nights on until 06:00 vs profile", "usage until 00:50 on 2 nights"],
  "warnings": [],
  "expires": "2026-11-14T01:30:00+05:30"
}
```

Savings in the example are illustrative, sized from the real readings. The Responder that wrote these was removed in Phase 3c: the housemate's asks and proposals go to `questions`.

## Tasmota timers

A plug has 16 timers. The app reads them all with `Timers` and writes one with `TimerN` plus a JSON value.

| Tasmota field | Values | Our use |
|---|---|---|
| `Enable` | 0, 1 | 1 when written |
| `Mode` | 0 time, 1 sunrise, 2 sunset | Agents write 0 only; imported 1 and 2 are kept and shown |
| `Time` | `HH:MM`, local time on the plug | From the proposal |
| `Window` | 0 to 15 min random offset | 0 |
| `Days` | 7 characters, Sunday first; `1` or the day letter = on, `0` or `-` = off | From the proposal |
| `Repeat` | 0 once, 1 weekly | 1 |
| `Output` | Relay number | 1 |
| `Action` | 0 off, 1 on, 2 toggle, 3 rule | 0 or 1 only |

- **Slots:** the Actuator writes only slots listed for the device (default 9 to 16). Slots 1 to 8 are imported as the owner's and never changed.
- **Global switch:** timers fire only when the plug's `Timers` setting is on. Import checks it; if it is off, that becomes a setup question, not a silent write.
- **Clock:** plugs must keep local time (A-02). Import reads `Time` and `Timezone` and raises a setup question when they are wrong.
- **Read-back:** after a write the Actuator reads the same slot and compares every field.
