# ADR-012: Every agent run kept as steps, written once at the end

Status: accepted
Date: 2026-12-02
Serves: FR-27, NFR-01
Builds on: ADR-005 (one door for model calls), ADR-009 (own agent loop)

## Context

`llm_calls` keeps each model call, so the Activity page (S3b-4) shows what the model read and wrote. It does not show the rest of a run: the tools the agent read, the checks code ran on its answer, the night rule, the question it saved, or a run that code stopped before any model call. The owner wants to check an agent step by step, with time, tokens and cost.

Tracing must not change what an agent decides, must stay cheap when the AI is off, and must never stop a run.

## Options
1. Add more rows to `llm_calls` for tools and checks.
2. A new `steps` table, written by each agent's own code.
3. A `traces` row per run and a `steps` table, filled by one small recorder (`trace.py`) that the shared places call: the model door (`Llm.step`), the tool door (`Tools.run`), and a few lines in each agent for checks, skips and sends.

## Decision

Option 3.
- `trace.run(...)` opens a run (a context variable holds it); `trace.step(kind, name, input)` times one step. Kinds: trigger, model, tool, check, send, skip.
- With no run open, both do nothing. Evals, the CLI and tests that open none record nothing.
- Steps stay in memory and are written in one transaction when the run ends. A failed write is logged, and the run goes on.
- A model step links its `llm_calls` row by id: tokens and cost are kept once.
- Each step keeps a short input and output: addresses and secrets hidden, cut at 400 characters.
- Steps do not nest. A step or model call inside an open step is not kept: for example the tool reads inside a check or inside the CP-SAT step (its time is in the outer step). Times are milliseconds from the run's start, so every step sits inside the run.
- Steps are kept `trace_days` (default 30) and then deleted daily. `llm_calls` stay: the budget reads them.

## Consequences

- One recorder, no code copied into each agent. An agent's prompts, tools and checks are unchanged, so the recorded evals replay as before.
- Skipped runs and runs stopped by an outage now show on Activity, with the step that stopped them.
- A crash in the middle of a run loses that run's steps (they are written at the end). Its model calls are still in `llm_calls`.
- Runs from before S6 have no steps; the page shows their model calls as before.
