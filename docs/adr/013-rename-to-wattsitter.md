# ADR-013: One name, Wattsitter, as a clean break

Status: accepted
Date: 2026-12-03
Serves: NFR-01 (runs unattended on the hub)
Builds on: ADR-006 (two programs, SQLite, one hub), ADR-011 (two layers of access)

## Context

The app shows "Wattsitter" since UI v2 (Phase 7). The code, the package, the command, the
Docker image, the settings in `.env`, the ntfy topic, the login cookie and the GitHub repo
still say AgentC. Two names confuse anyone who reads the code, and a reviewer can't tell
the app from the earlier research system of the same name.

The hub runs alone. Its reading history can't be made again. The owner's phone gets its
pushes on a topic made from the secret. A rename must not lose data, stop pushes without
anyone noticing, or break the deploy (`git pull && docker compose up -d --build`).

## Options

1. Keep the old names inside; only the screens say Wattsitter.
2. Rename, but keep the old names working for a while (an `agentc` command, `AGENTC_*`
   read as a fallback, the old topic and cookie).
3. Rename everything at once (a clean break), and move the hub in one planned step.

## Decision

Option 3, asked for by the owner. One hub and one phone make a planned switch cheap, and
aliases would keep the old name in the code with no date to remove them.

What changes:
- Package `agentc` becomes `wattsitter` (`src/wattsitter`); the command is `wattsitter`
  only; the image is `wattsitter:local`; the web app is `wattsitter.app:app`.
- Every setting moves from `AGENTC_X` to `WATTSITTER_X` (HUB, TOPIC, NTFY_URL, SECRET,
  PASSWORD, TAILSCALE_USER, HOSTS, CONFIG, DATA, DATA_DIR, UID, GID). The old names are no
  longer read. The deploy rewrites the hub's `.env` once. If an old name is still set, every
  program stops at start and says which ones to rename: a plain `git pull` before the
  rewrite would otherwise start with no data folder, login or phone, and say nothing.
- The ntfy topic becomes `wattsitter-` plus the same 12 characters made from the secret.
  The phone subscribes to the new topic during the deploy.
- The login cookie becomes `wattsitter_login`: the owner signs in once again.
- The "read replies aloud" switch in the setup chat is kept in the browser under a new key,
  so it is off once on each browser.
- The timer notes the app wrote ("set by AgentC after your tap", "moved to ... by AgentC
  after your tap") are rewritten in app.db once (schema 21). Notes the owner wrote stay.
- The repo becomes `PaSathees/wattsitter`; the hub folder `~/agentc-edge` becomes
  `~/wattsitter`; the Mac folder `projects/agentc-edge` becomes `projects/wattsitter`.

What does not change:
- The secret file and the button tokens made from it. Old pushes on the phone still work.
- The data files in `/data`: `energy.db`, `app.db`, `ntfy.db`, `secret`. They never had
  the old name.
- The Compose service names (logger, jobs, web, ntfy) and ports (8765, 8090).
- The agents' prompts. They never named AgentC, so the recorded evals stay valid.
- Mentions of the research AgentC (the thesis, the paper) and past CHANGELOG entries.
  They are history.

## Consequences

- One name in code, image, settings and repo. A search for `agentc` finds only history.
- The deploy is a planned step, not a plain `git pull`. A new folder is a new Compose
  project, so the old containers must stop first, or two loggers would write at once.
- Pushes stop until the phone subscribes to the new topic. The deploy checks a test push
  arrives before the old topic is removed from the phone.
- A test fails if `agentc` comes back into the code, the Docker files, CI or the scripts.

## Deploy on the hub (once)

Run from the Mac, step by step; each step says what to see.

1. Rename the repo on GitHub (from the Mac, after the PR is merged):
   `gh repo rename wattsitter --repo PaSathees/agentc-edge --yes`.
   GitHub sends the old URL on to the new one.
2. On the hub, stop the stack and back up `/data` (the containers stopped, so the files
   are still):
   `cd ~/agentc-edge && docker compose down`
   `sudo tar -C / -czf ~/data-before-wattsitter-$(date +%F).tgz data`
   Check: `tar -tzf ~/data-before-wattsitter-*.tgz | head` lists `data/energy.db`,
   `data/app.db` and `data/secret`.
3. Copy `.env`, rewrite its names, move the folder, point git at the new URL:
   `cp .env ~/env-before-wattsitter && sed -i 's/^AGENTC_/WATTSITTER_/' .env`
   `cd ~ && mv agentc-edge wattsitter && cd wattsitter`
   `git remote set-url origin https://github.com/PaSathees/wattsitter.git && git pull`
   (HTTPS: the hub has no GitHub key, and a public repo needs none to pull.)
   Check: `grep -n AGENTC_ .env` shows only comment lines (a line starting `export ` or a
   space is missed by the sed: fix it by hand), and `grep -c '^WATTSITTER_DATA_DIR=/data' .env`
   prints 1.
4. Start: `docker compose up -d --build`. Check: `docker compose ps` shows four services
   up; `curl -s localhost:8765/health` says ok.
5. Phone: `docker compose exec jobs wattsitter ping` prints the new topic. (If `.env` sets
   `WATTSITTER_TOPIC`, the topic keeps that value and the phone needs no change.) In the ntfy app,
   subscribe to it (same server). Check the test push arrives, then remove the old
   `agentc-...` topic.
6. Sign in on the phone and the Mac again (the cookie name changed).
7. Tidy: `docker image rm agentc-edge:local`. Keep the backup a week.

On the Mac, after the merge: move `projects/agentc-edge` to `projects/wattsitter`, then
`rm -rf .venv && uv sync` (the old `.venv` holds the old folder's path), set its remote the
same way, and update the workspace `.claude/launch.json`. `scripts/dev.py --from-hub` works
again once the hub folder is moved (it runs `cd ~/wattsitter` over ssh).

Rollback (if step 4 or 5 fails): `cd ~/wattsitter && docker compose down`,
`mv ~/wattsitter ~/agentc-edge && cd ~/agentc-edge`, `cp ~/env-before-wattsitter .env`,
`git remote set-url origin https://github.com/PaSathees/agentc-edge.git` (GitHub still
redirects), `git checkout <the commit before the merge>`, `docker compose up -d --build`.
Later, `git checkout main` before the next `git pull` (the checkout leaves no branch).
The data needs no rollback: only app.db's timer notes changed (schema 21). An older app
sets the version back to 20 and keeps the new notes; the next upgrade runs schema 21 again,
which changes nothing the second time. If a data file is damaged, stop the stack and restore
it from the backup with `sudo tar -C / -xzf ~/data-before-wattsitter-DATE.tgz`.

Done on the hub on 2026-12-03: every reading kept, the phone on the new topic, signed in
again. The one surprise: the first `set-url` used the SSH form, which the hub can't use.
