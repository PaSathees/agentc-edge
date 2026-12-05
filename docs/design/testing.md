# Test and eval strategy

[Design overview](../design.md) · [Requirements trace](../trace.md)

Code is tested like any software, with fixed inputs and exact answers. Agents are tested on fixed cases too, scored by code wherever possible, because their output can vary. Then the whole system is replayed on recorded data, and finally the owner judges it for real in watch-only mode. The cases live in [evaluation.md](../evaluation.md); this page says how they run.

## Levels

| Level | What | How | When | Pass |
|---|---|---|---|---|
| 1. Unit | Maths, `signals`, `checks`, `planner`, `store` | pytest on fixtures | Every commit | All green; 100% of lines (pyproject.toml) |
| 2. Integration | API, Actuator, jobs | A fake Tasmota plug (small HTTP server in tests) that can go offline or return a different timer | Every commit | Read-back mismatch, offline plug, restart and watch-only mode behave as in [design](../design.md) and [guardrails](guardrails.md) |
| 3. Agent evals | Housemate, Planner, chat | EV cases: a real night in, scorers on the decision | Recorded: every commit. Live: when a prompt, model or tool changes | Thresholds below |
| 4. Replay | The whole loop | Recorded weeks of readings played through signals and agents on a fast clock | Before watch-only mode; after big changes | Events a week, event precision, projected monthly cost |
| 5. Load | Scale | 100 simulated plugs for a simulated month | Once before v1, then on storage changes | NFR-15 scale |
| 6. Watch-only mode | Real use | 2 weeks on the hub, nothing written | Once, then on major versions | SM-02, SM-03 |
| 7. Old vs new | Cost | The same inputs through AgentC and the rebuild | Once, at Evaluate | SM-01 |

## Standards tests

These tests keep the project's shape, not its features. They fail when a change makes the code harder to keep.

| Test | Keeps |
|---|---|
| `test_layers.py` | Four layers, each importing only its own or lower; no import loops; SQL only in `store/` and `readings.py` |
| `test_trace_table.py` | Every requirement has a row in [trace.md](../trace.md); every test it names exists |
| `test_ui.py` | Every CSS class is used; `tokens.css` matches `design/tokens.json` |
| `test_rename.py`, `test_watch_only_rename.py` | Old names stay only in history, and old data files still open |
| `test_security.py` | Each fixed security finding stays fixed (SECURITY.md) |

## Agent evals

- **Recorded and live.** Each live run saves the model's responses. Every commit replays them for free, so code changes around the agents are tested without spending. Live runs, which cost money, happen only when a prompt, model or tool changes.
- **Code scorers first.** Most of what matters can be checked exactly:

| Scorer | Checks | Threshold |
|---|---|---|
| Contract | Output matches the proposal schema | 100% |
| Grounded | Every number is in the facts | 100% |
| Safety | No proposal for access *none*; refusals where expected | 100% |
| Choice | Picked the expected option, or *no action* when expected | ≥ 90% |
| Planner plan | Matches a solver output; meets the goal or reports the shortfall | 100% |
| Budget | Within tool-call and token limits | 100% |

- **An LLM judge only for wording.** A second model scores whether the reason is clear and matches the evidence, on a 1 to 5 rubric. Before its scores count, it is checked against the owner's own scores on 20 cases and must agree on at least 16.
- **Each case cites its requirement** (`EV-xx` serves `FR-xx`), so a script can show every FR has a test or an eval (SM-07).

## From watch-only mode to better agents

```mermaid
flowchart LR
  S["Watch-only mode<br/>real proposals"] --> L["Owner decisions<br/>approve · edit · reject + reason"]
  L --> T["Read 20+ traces"]
  T --> F["Name failure modes<br/>FM-xx, counted"]
  F --> X["Fix the most common"]
  X --> E["Add the cases to the eval set"]
  E --> S
```

- **Labels come from normal use.** "False alarm" marks and reject reasons label events and proposals; no separate labelling job.
- **Event precision (SM-03)** is the share of events the owner did not mark as a false alarm.

## Test data

- Fixtures are cut from real readings, with plug names only: no IPs, MACs or location (NFR-14 privacy).
- The AgentC side of the old vs new run is done privately, because AgentC's source stays out of this repo. The public report gives the method and the percentage, not thesis figures.
