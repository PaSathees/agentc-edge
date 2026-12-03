# ADR-011: Two layers of access: config.toml sets the most, the app can lower it

Status: accepted
Date: 2026-11-26
Serves: FR-30, NFR-12
Amends: the access decision in plan.md (access is set per device in config.toml)

## Context

What the agents may do with a device (none, advice or write) lived only in config.toml. Changing it meant editing a file on the hub and restarting. Day to day, the owner wants to say "leave this one alone for now" from the phone, for example while a print runs or a guest uses the TV. But a login to the web app must never be enough to let the agents switch more than the owner set on the hub.

## Options
1. Keep access only in config.toml.
2. Move access into app.db and edit it in the app.
3. Keep config.toml as the ceiling, and let the app only lower it, per device.

## Decision

Option 3.
- config.toml is the hard limit, changed only on the hub.
- The device page offers Nothing, Ask me and Switch. Levels above config.toml are shown but cannot be chosen, and the server refuses them too. Choosing the config level clears the app's limit.
- The limit is kept in app.db (`settings`, key `access:<mac>`), and every change is audited (`access_limit`, actor owner).
- `limits.limited(cfg, db, site)` gives the config with each device at the lower of the two. It is applied where the config meets app.db: each web request, each jobs pass (so `wattsitter run` sees a change at its next pass), and the CLI. Every reader of `device.access` (agent checks, Planner, Assistant, Actuator, pages) then sees the same, lowered value.

## Consequences

- A stolen or shared app login can make the agents do less, never more.
- Timer slots stay in config.toml only, for now.
- Code that reads config.toml without app.db (`wattsitter find`, `wattsitter log`, `wattsitter eval`) sees the ceiling. None of them write to plugs.
