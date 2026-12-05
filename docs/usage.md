# Using Wattsitter

[README](../README.md) · [Setup](setup.md) · [Glossary](glossary.md)

Set it up first with [setup.md](setup.md). Then you use it in two places: the web app on your phone or computer, and the `wattsitter` command on the hub.

## The web app

Open `http://<the hub>:8765`. Five tabs:

| Tab | What you do there |
|---|---|
| Home | See the month against your carbon goal, what needs you, and the next step |
| Plan | The week's plan to the goal. **Do it**, **Done** or **Not now** on each change. A timer change can be undone for a day |
| Ask | Ask about your home's electricity. The Assistant answers from the readings and can draft a change. Nothing is done until you tap. Once an answer has come, the log icon at the top opens the chat's log: each answer's run, and what they cost |
| Devices | Set up each device by chatting. Your **Save** is the only thing that writes its card |
| Log | Every signal, question, change and AI run, with how it decided |

The gear opens Settings: watch-only mode, quiet hours, the phone, and each device's access (none, read or write).

**Watch-only mode** is on at first. The agents ask and suggest, but nothing is written to a plug. Turn it off in Settings when you trust what it suggests.

## On your phone

Questions come as ntfy messages with buttons. A small load left on at night waits until 07:00. The day's notes come at 21:00. A tap does the same as the button in the web app.

## Commands

In Docker, run each as `docker compose exec jobs wattsitter ...`. None of them change a plug, except `answer` with a switch-off choice, which goes through the same checks as a tap.

| Command | Does |
|---|---|
| `wattsitter find` | Finds the Tasmota plugs on your home network and prints their config lines. Reads only |
| `wattsitter ping` | Sends a test message to your phone, with a tap test |
| `wattsitter run` | The jobs service: the due jobs every minute, for good. `wattsitter log` is the logger service |
| `wattsitter timers` | Reads every plug and shows its timers in plain words. Also reads what each plug does on its own (auto-off, rules) for the house model. Problems come last |
| `wattsitter profile Plug-6` | Shows a plug's usual week, hour by hour, and the kWh it used |
| `wattsitter watch` | Runs the checks that are due now and shows new signals. With an API key, the housemate looks at each one and decides: ignore, note or ask. With `WATTSITTER_HUB` in `.env`, due questions go to your phone through ntfy: the night's as one message at 07:00, the day's notes at 21:00 |
| `wattsitter questions` | The housemate's open questions, numbered, with when each one reaches you (07:00 for a small load at night) |
| `wattsitter answer 3 2` | Answers question 3 with choice 2, as a tap would. "That's normal" saves a habit; a switch off goes through the same checks as a tap |
| `wattsitter look 12 --at "2026-11-02 02:10"` | Runs the housemate on one saved signal and shows the tools it used and its decision |
| `wattsitter replay --days 14 [--look]` | Plays past days through the watch pass, and the housemate with `--look`. Your real data is not changed |
| `wattsitter eval [--live] [--case EV-30]` | Scores the agents on real nights and weeks: replays recorded steps free, or asks the model again (only the cases named, if any). From the repo with `uv run` (see Develop), not in Docker |
| `wattsitter goal` | The month so far and where it is heading, in kWh and kgCO2e, against your `[goal]` if one is set: on track, at risk or off track |
| `wattsitter plan` | Runs the weekly Planner on the house now and shows its plan: each change before and after, its saving, and whether it is ready or only to talk over. Saves nothing (costs about USD 0.02) |
| `wattsitter learn` | Learns each plug's usual week and standby level now (the jobs do it daily) |
| `wattsitter policy [Plug-1]` | Every threshold: its value, where it came from, and why |
| Devices page (`/setup` in the inbox) | Set up each device by chatting: it reads the plug, asks a few questions, shows a card; only your Save writes it. Talk instead of type on https |
| Plan tab (`/plan`) | The week's plan to the monthly goal: Do it, Done or Not now on each change, a day's undo for timer changes, and a chat to talk each item or the whole plan over |
| Ask tab (`/ask`) | Ask about the home's electricity; the Assistant answers from the readings and drafts a habit, a timer change or a switch off, done only on your tap |
| `wattsitter house` | Shows what the system knows about each device: its card, timers and habits, as the agent will read it |
| `wattsitter house Plug-6 kind=computer room=study` | Changes a device's card. Keys: kind, room (where it is), what, notes, must_run, why.N (why timer N is set) |
