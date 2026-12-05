# Security

## Report a problem

Please open a [private security advisory](https://github.com/PaSathees/wattsitter/security/advisories/new) on GitHub, not a public issue. I will answer within a week.

## What it protects, and what it does not

- **It runs at home.** The hub reads your plugs over your home network. No port is opened to the internet. To answer away from home, use Tailscale, a private network between your own devices.
- **The pages need your login.** The inbox and the setup chat open only for you: your Tailscale login through Tailscale Serve (`WATTSITTER_TAILSCALE_USER`), or a password (`WATTSITTER_PASSWORD`, a signed cookie for 30 days). Sign out ends every copy of that cookie. The Tailscale header counts only on a request from the hub itself. With neither set, the pages are open to your network and nothing can be written to a plug.
- **Only the hub's own names are answered.** A request for any other host name is refused, which blocks DNS rebinding (a web page that renames itself to reach the hub through your browser).
- **Pages stay in their own window.** No other site can show them in a frame, and the browser runs only the hub's own script files, never script inside a page (web/headers.py).
- **ntfy is open to your network.** Anyone on it can read your messages if they learn the topic, which is made from the hub's secret, so it is hard to guess. ntfy sees only its own folder (`data/ntfy`), never the secret or your readings, and runs on its own network, not the hub's.
- **Buttons are signed.** Each answer needs a token signed with the hub's secret (`data/secret`). Once a question is answered, its token does nothing.
- **What leaves the hub:** the housemate's prompts to the Anthropic API (no IP or MAC addresses), and on iPhone a message id that ntfy.sh relays to wake the app. Your readings stay on the hub.
- **A plug changes only after your tap**, only for a device you set to `write`, and only with watch-only mode off and a login set. The agents' changes: at most 4 a plug a day. Your own taps on a device's switch: at most 30, so a stuck button cannot flap the relay. One change at a time; each one is read back and kept in the history. A switch off can be undone for a day. `must_run = true` in config.toml keeps a device on whatever the app says.
- **The Tailscale name is trusted from the hub itself.** Tailscale Serve runs on the hub, so a request from 127.0.0.1 with a `Tailscale-User-Login` header counts as that user. Never put another proxy in front of the app on the hub: it would be trusted too. Keep Tailscale Funnel (which opens a port to the internet) off.

## Threat model (2026-12-03)

Three walls. For each: who stands outside it, what they could try, and what stops them.

| Wall | Who is outside | What they could try | What stops it |
| --- | --- | --- | --- |
| A. Internet | Anyone | Reach the hub | No open port. Only Tailscale (wall C) reaches in |
| A. Internet | Anthropic, ntfy.sh | Read what the hub sends | Prompts carry no IP or MAC addresses; ntfy.sh gets only a message id |
| B. Home network | A guest phone, a smart TV, a hacked gadget | Open the pages on port 8765 | Login (password or Tailscale); host check |
| B. Home network | The same | Read or fake pushes on ntfy, port 8090 | Only with the topic (S9) |
| B. Home network | The same | Switch a plug directly (no password on the plug) | Nothing in the app: the plug itself has no lock (S10) |
| B. Home network | The same | Listen to plain HTTP and catch the password | Nothing on the home path; the tailnet path is HTTPS (S11) |
| B. Home network | A web page in your own browser | Send a form to the hub (CSRF), rename itself to the hub (DNS rebinding), or show the hub in a frame | Form tokens; host check; no framing (S3) |
| C. Tailnet | Your phone and Mac | (trusted) | Tailscale login through Serve |
| C. Tailnet | Another device on your tailnet, a shared or tagged one | Open the pages | Its Tailscale login is not on the list, so it needs the password |
| Inside the hub | A hole in one container (ntfy listens on the network) | Read the secret and make any button or sign-in; send the Tailscale header from 127.0.0.1 | ntfy sees only its own folder (S2) and has its own network (S17); no extra Linux powers, read-only file systems (S5) |
| Inside the hub | Text from a plug, a card or the model | Run as script in the pages (XSS), or talk the agents into a change | Every template escapes; the content policy runs no inline script; a change needs your tap, within config.toml's access ceiling (ADR-011) |
| Inside the hub | A bug, or two taps at once | Switch a plug too often | 4 agent changes a plug a day, 30 owner taps, one change at a time (S4) |
| Inside the hub | A runaway agent | Spend money on the model | `[llm] month_usd` stops calls once spent |

## Findings (Phase 6, 2026-12-03; S17 to S22 from the milestone review, 2026-12-05)

Fixed means a test failed first and passes now. Guard means the test passed the first time: it keeps what was already safe from being undone. Tests are in `tests/test_security.py`.

| ID | Finding | Risk | Done |
| --- | --- | --- | --- |
| S1 | ntfy v2.11.0 had a critical code injection hole (CVE-2026-39087, fixed in 2.22.0), and 21 critical and 61 high holes in all. It listens on the home network and the tailnet | High | Fixed: v2.38.1 (17 days old). Its scan: 1 critical and 11 high, all in its Alpine base, none in ntfy |
| S2 | ntfy's container saw all of `/data`: the secret, app.db and the reading history. A hole in ntfy would give out the key that signs every button and sign-in | High | Fixed: ntfy mounts only `data/ntfy` |
| S3 | No security headers. With a Tailscale login, which comes with every request, another site could show a page in a hidden frame and trick a tap | Medium | Fixed: no framing, a content policy (only the hub's own scripts, no eval), no referrer, no type guessing. htmx no longer needs eval (Home's charts load from home.js) |
| S4 | The daily write limit counted, then wrote, as two steps. Two taps at once (two web requests, or a tap and `wattsitter answer`) both passed with 3 writes done | Medium | Fixed: a lock file beside app.db holds from the checks to the history row. Left: two Undo taps at once can both switch the same plug back on (harmless: it was meant to be on; uses 2 of the 4 writes) |
| S5 | Containers kept Docker's default Linux powers | Low | Fixed: `cap_drop: [ALL]`, `no-new-privileges` on all four. Since 2026-12-05 also read-only file systems, memory and process limits, and images pinned by digest (Dependabot proposes updates) |
| S6 | The image carried pip with 6 known holes; the app never runs it | Low | Fixed: removed from the image |
| S7 | One wrong password a second, for the whole hub: a short password falls in days. Someone guessing also slows your own sign-in | Low | Fixed: Settings warns under 12 characters. The limit itself stays (the hub runs alone; no lockouts) |
| S8 | Base image (Debian 12): 19 high. 17 have no Debian fix yet; zlib and PAM do | Low | Recorded: none is reached from outside (krb5, PAM, util-linux unused; SQLite runs only the app's own SQL). Each deploy builds on the newest `python:3.12-slim-bookworm` |
| S9 | ntfy has no login. Anyone who learns the topic (48 bits from the secret) can read questions and send fake pushes, with buttons that go anywhere | Medium | Recorded: the topic is hard to guess. Later slice: ntfy users with deny-all, a token for the hub, a login in the phone app |
| S10 | The Tasmota plugs have no password. Anyone on the home network can switch them or change timers, past the Actuator and its limit, and set names that reach the model | Medium | Recorded: the home network is trusted. Names are escaped; a name cannot make a change without your tap. Later slice: a plug password the Actuator sends |
| S11 | Plain HTTP on the home network: a device that listens in could read the password or the cookie | Low | Recorded: Wi-Fi encryption keeps outsiders off; use the tailnet address (HTTPS) away from home. Phone buttons need the home address |
| S12 | Any program on the hub that sends the Tailscale header counts as you | Low | Recorded: only Tailscale Serve and the app's own three containers share the hub's network (ntfy no longer does, S17). No other proxy; Funnel off |
| S13 | Form tokens are one per action and never expire; token parts are joined with "/" | Low | Recorded: another site cannot read them, which is what CSRF needs. A new format would void every button on the phone and every sign-in. Since 2026-12-05 the web app keeps no access log, so the button links (tokens in the URL) are not in `docker logs` |
| S14 | Each app container gets the whole `.env`, so the logger holds the API key it never uses | Low | Recorded: one file, one image, same code in all three |
| S15 | Two GET pages write a little: a signed read link marks notices read; Ask remembers the open chat | Low | Recorded: harmless, and the read link is signed. Ask's writes now need a visit from the hub's own pages (S22) |
| S16 | The rename backups on the hub hold the API key and the secret (`~/env-before-wattsitter`, `~/data-before-wattsitter-*.tgz`) | Medium | Owner checks modes below; delete both after 2026-12-10 (ADR-013 keeps them a week) |
| S17 | ntfy shared the hub's network. A hole in ntfy could send the Tailscale header from 127.0.0.1 and be you: read every page, end watch-only mode, switch a plug | Medium | Fixed: ntfy has its own network and publishes only port 8090; on it, 127.0.0.1 is its own |
| S18 | The secret file was made empty, then written. A service reading it in between got an empty key, and signed pushes with it | Low | Fixed: written under a temporary name, then linked in place in one step |
| S19 | Sign out cleared only this browser's cookie. A copy kept working for up to 30 days | Low | Fixed: each Sign out starts a new round; a cookie is signed for its round |
| S20 | "Must always run" lived only on the card in app.db, so a stolen login could turn it off | Low | Fixed: `must_run = true` in config.toml, which the app cannot lower; the Actuator checks it at write time |
| S21 | Plug calls followed redirects: a device posing as a plug could send the hub to other addresses | Low | Fixed: a redirect is an error (devices/base.py `fetch`), in the app and the logger |
| S22 | `/ask/new` and `/ask?plug=` changed the open chat on a GET, so a link on another site could close it | Low | Fixed: they change it only when the browser says the visit came from the hub's own pages (`Sec-Fetch-Site`) |
| G1 | Every POST but sign-in needs a signed token; a wrong one changes nothing | | Guard |
| G2 | A token for one purpose opens no other (an undo token is no answer) | | Guard |
| G3 | Templates escape: script in a device name or a plug timer shows as text; the one `|safe` is a fixed `<br>`; only icons.py makes raw HTML | | Guard |
| G4 | Sign-in never redirects off the hub (`//x`, `/\x`, tab and new line tricks, full URLs) | | Guard |
| G5 | No route takes an address to call (SSRF): the hub calls only addresses from config.toml and `.env` | | Guard |
| G6 | SQL: values always go as `?` parameters; the few f-strings join fixed table and column names | | Read by hand |

## Scans (2026-12-03)

- **Image** (`docker scout`): the app's own Python libraries have no known holes. Left: Debian base (S8).
- **ntfy image** (`docker scout`): S1.
- **Development tools** (pytest, ruff, basedpyright) are not scanned: they never ship in the image.

To scan again: `docker build -t wattsitter:local . && docker scout quickview wattsitter:local` and `docker scout quickview binwiederhier/ntfy:<version>`.

## Checks on the hub (read only)

The secret and `.env` should be readable by you only (mode 600), and `/data` closed to others:

```bash
stat -c '%a %U %n' ~/wattsitter/.env /data /data/secret /data/ntfy ~/env-before-wattsitter ~/data-before-wattsitter-*.tgz
```

Expect `600` for the files and `700` or `750` for `/data`. Fix a wider one with `chmod 600 <file>`.
