"""config.toml: the site, its plugs, file paths and tariff. The real file is never committed.

Only [site] (name, time zone) and [plugs] are needed to start; the rest is optional.
"""

import math
import os
import secrets
import tempfile
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, get_args
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from wattsitter.calc import (
    Band,
    Factor,
    Period,
    Schedule,
    TimeOfUse,
    block_rate,
    kgco2e,
    month_lkr,
    saving_lkr,
    tou_mean_rate,
    tou_rate,
)
from wattsitter.policy import DEFAULT, Policy, override

Tariff = tuple[Schedule, ...] | TimeOfUse

Effort = Literal["low", "medium", "high", "xhigh", "max"]


@dataclass(frozen=True)
class Tier:
    """A model size: small for the housemate and chat, mid for the Planner (ADR-005)."""

    model: str
    usd_in: float  # USD per million tokens in, from the provider's price page
    usd_out: float  # USD per million tokens out
    effort: Effort  # how hard the model thinks; more effort costs more tokens


@dataclass(frozen=True)
class Budget:
    month_usd: float  # all model calls in a calendar month (NFR-01)
    run_usd: float  # one agent run
    plan_usd: float = 0.25  # one weekly Planner run: it reads the whole house on a bigger model


TIERS = {
    "small": Tier("claude-haiku-5-5", 0.10, 0.50, "low"),
    "mid": Tier("claude-sonnet-5-5", 2.0, 10.0, "medium"),
}
BUDGET = Budget(month_usd=3.0, run_usd=0.05, plan_usd=0.25)
ACCESS = ("none", "advice", "write")  # never changed; proposals only; written after approval
SLOTS = tuple(range(9, 17))  # timers the system may use; 1 to 8 stay the owner's
TRACE_DAYS = 30  # run steps kept (S6); [llm] trace_days


@dataclass(frozen=True)
class Owner:
    """Where messages to the owner go (FR-31: questions on the phone), from .env.

    WATTSITTER_HUB is how the phone reaches the hub: http://192.168.1.50 at home, http://100.x.y.z
    with Tailscale, or https://NAME.ts.net behind Tailscale Serve."""

    hub: str  # no port, no trailing slash
    topic: str = ""  # the ntfy topic; empty: made from the secret, so nobody can guess it
    ntfy_url: str = "http://127.0.0.1:8090"  # where this app publishes: ntfy in the same stack

    @property
    def inbox_url(self) -> str:
        """The inbox and the buttons: port 8765 at home; Tailscale Serve puts it on 443."""
        return self.hub if self.hub.startswith("https://") else f"{self.hub}:8765"

    @property
    def phone_ntfy(self) -> str:
        """The ntfy server as the phone adds it: 8090 at home, 8443 through Tailscale Serve."""
        return f"{self.hub}:8443" if self.hub.startswith("https://") else f"{self.hub}:8090"


OLD_PREFIX = "AGENTC_"  # the settings' names before the rename (ADR-013)


def refuse_old_names() -> None:
    """Stop if .env still has the old names. Else the app would start with no data folder,
    login or phone, and say nothing (ADR-013)."""
    if old := sorted(k for k in os.environ if k.startswith(OLD_PREFIX)):
        raise SystemExit(f"Rename {', '.join(old)} in .env: each {OLD_PREFIX} becomes WATTSITTER_"
                         " (ADR-013).")  # fmt: skip


def logins() -> tuple[str, frozenset[str]]:
    """Who may open the web pages, from .env: the password, and the Tailscale logins.
    With neither, the pages are open, so nothing is ever written to a plug."""
    users = os.environ.get("WATTSITTER_TAILSCALE_USER", "")
    return (os.environ.get("WATTSITTER_PASSWORD", ""),
            frozenset(u.strip().lower() for u in users.split(",") if u.strip()))  # fmt: skip


def owner() -> Owner | None:
    """The phone's settings from the environment (.env). None: WATTSITTER_HUB not set."""
    if not (hub := os.environ.get("WATTSITTER_HUB", "").rstrip("/")):
        return None
    return Owner(hub, os.environ.get("WATTSITTER_TOPIC", ""),
                 os.environ.get("WATTSITTER_NTFY_URL", "http://127.0.0.1:8090"))  # fmt: skip


@dataclass(frozen=True)
class Rule:
    kind: str  # "latest_off": the device may run until `time`; other kinds come later
    time: str  # local HH:MM
    hard: bool  # a hard rule blocks a draft; a soft one adds a warning
    text: str  # the owner's own words, shown with a warning


@dataclass(frozen=True)
class Device:
    """What is plugged into a plug, and what the system may do with it (FR-04)."""

    name: str  # the owner's name; the only name a model sees
    access: str = "advice"  # new devices start at advice
    slots: tuple[int, ...] = SLOTS
    rules: tuple[Rule, ...] = ()
    policy: Policy = DEFAULT  # the defaults, then learned, then the site's, then its own
    own: frozenset[str] = frozenset()  # policy names set in this device's own section
    learned: dict[str, str] = field(default_factory=dict)  # names learned, with why
    must_run: bool = False  # never switched off, whatever the app says (S20)


@dataclass(frozen=True)
class Goal:
    """The owner's monthly carbon goal for the metered plugs (FR-22). Only the owner sets it."""

    month_kg: float  # kgCO2e a month
    at_risk: float = 0.9  # a projection over this share of the goal is "at risk"


@dataclass(frozen=True)
class Config:
    site: str
    tz: str  # IANA name, e.g. "Asia/Colombo"
    plugs: dict[str, str]  # name -> IP
    tariff: Tariff | None  # None: costs in kWh only
    tariff_source: str  # where the rates came from, for the owner reading config.toml
    levy: float  # tax on the whole bill, e.g. 0.025 for 2.5%; 0 if none
    month_kwh: float  # the whole house's units in a 30-day month, from the bill
    factor: Factor | None  # the grid's kgCO2e per kWh, with its source; None: no carbon
    tiers: dict[str, Tier]
    budget: Budget
    devices: dict[str, Device]  # plug name -> device; a plug not listed is a Device of its name
    policy: Policy  # the site's thresholds: the defaults, with [policy] on top
    own: frozenset[str]  # policy names set in [policy]
    app_db: Path
    energy_db: Path
    owner: Owner | None = (
        None  # None: no WATTSITTER_HUB, so no messages; questions wait in the inbox
    )
    goal: Goal | None = None  # None: no monthly goal set
    trace_days: int = TRACE_DAYS  # run steps are kept this many days (ADR-012)


def load(path: str | Path) -> Config:
    """Read config.toml; a bad time zone or tariff fails here, not on the first bill."""
    path = Path(path)
    with path.open("rb") as f:
        raw = tomllib.load(f)
    site, paths, tariff, carbon = (
        raw["site"],
        raw.get("paths", {}),
        raw.get("tariff"),
        raw.get("carbon"),
    )
    data = Path(
        os.environ.get("WATTSITTER_DATA", path.parent)
    )  # the data folder: the database files
    llm = raw.get("llm", {})  # model calls: optional, defaults above
    site_policy = override(DEFAULT, raw.get("policy", {}), where="[policy]")
    try:
        ZoneInfo(site["tz"])
    except ZoneInfoNotFoundError:
        raise ValueError(f"unknown time zone {site['tz']!r} in {path}") from None
    return Config(
        site=site["name"],
        tz=site["tz"],
        plugs=raw["plugs"],
        tariff=_tariff(tariff) if tariff else None,
        tariff_source=tariff["source"] if tariff else "",
        levy=tariff.get("levy", 0.0) if tariff else 0.0,
        month_kwh=(tariff or {}).get(
            "month_kwh", site.get("month_kwh", 0.0)
        ),  # under [site] in older configs
        factor=Factor(carbon["id"], carbon["factor"], carbon["source"], carbon["valid_from"])
        if carbon
        else None,
        tiers={**TIERS, **{k: _tier(t) for k, t in llm.get("tiers", {}).items()}},
        budget=Budget(
            llm.get("month_usd", BUDGET.month_usd),
            llm.get("run_usd", BUDGET.run_usd),
            llm.get("plan_usd", BUDGET.plan_usd),
        ),
        devices={plug: _device(plug, d, site_policy) for plug, d in raw.get("devices", {}).items()},
        policy=site_policy,
        own=frozenset(raw.get("policy", {})),
        app_db=data / paths.get("app_db", "app.db"),
        energy_db=data / paths.get("energy_db", "energy.db"),
        owner=owner(),
        goal=_goal(raw.get("goal"), carbon is not None, path),
        trace_days=int(llm.get("trace_days", TRACE_DAYS)),
    )


@dataclass(frozen=True)
class Rates:
    """One kWh's price and carbon, for numbers that add up (the Plan page): LKR per kWh and
    kgCO2e per kWh; None where config.toml has no [tariff] or [carbon]."""

    lkr: float | None
    kg: float | None


def rates(cfg: Config) -> Rates:
    """From config.toml only. A block tariff: the rate of the band the bill's month
    (month_kwh) falls in, levy in. Time of use: the day's rates averaged by hours, levy in.
    Carbon: the grid factor."""
    lkr = None
    if isinstance(cfg.tariff, TimeOfUse):
        lkr = tou_mean_rate(cfg.tariff, levy=cfg.levy)
    elif cfg.tariff:
        lkr = block_rate(cfg.month_kwh, cfg.tariff, levy=cfg.levy)
    return Rates(lkr, cfg.factor.value if cfg.factor else None)


def secret(cfg: Config) -> str:
    """The key that signs the phone's buttons: WATTSITTER_SECRET if set, else a file in the data
    folder, made on first use. So nobody has to make one."""
    if s := os.environ.get("WATTSITTER_SECRET", ""):
        return s
    path = cfg.app_db.parent / "secret"
    if path.exists():
        return path.read_text().strip()
    # written in full under a temporary name, then put in place in one step: another service
    # never reads it empty (S18). If one got there first, its key is the key. The name is
    # random: in Compose every service is process 1, so a process id is not unique.
    fd, name = tempfile.mkstemp(prefix=".secret-", dir=path.parent)  # the owner reads it only
    tmp = Path(name)
    with os.fdopen(fd, "w") as f:
        f.write(secrets.token_hex(32))
    try:
        os.link(tmp, path)
    except FileExistsError:
        pass
    finally:
        tmp.unlink()
    return path.read_text().strip()


def _device(plug: str, d: dict[str, Any], site: Policy) -> Device:
    if (access := d.get("access", "advice")) not in ACCESS:
        raise ValueError(f"access must be one of {', '.join(ACCESS)}, not {access!r}")
    slots = tuple(d.get("slots", SLOTS))
    if len(set(slots)) != len(slots) or not all(isinstance(s, int) and 1 <= s <= 16 for s in slots):
        raise ValueError(f'[devices."{plug}"] slots must be different numbers from 1 to 16')
    rules = tuple(Rule(**r) for r in d.get("rules", []))
    if not isinstance(must := d.get("must_run", False), bool):
        raise ValueError(f'[devices."{plug}"] must_run is true or false')
    own = d.get("policy", {})
    policy = override(site, own, where=f'[devices."{plug}".policy]')
    return Device(d["name"], access, slots, rules, policy, frozenset(own), must_run=must)


def device(
    cfg: Config, plug: str, learned: Mapping[str, tuple[float, str]] | None = None
) -> Device:
    """The device on a plug, by the plug's name. A plug not listed gets the site's policy.

    learned: the plug's learned values (name -> value, why). Each fills in only what the
    owner did not set, in [policy] or in the device's own section.
    """
    d = cfg.devices.get(plug, Device(plug, policy=cfg.policy))
    fill = {k: v for k, v in (learned or {}).items() if k not in cfg.own | d.own}
    if not fill:
        return d
    policy = replace(d.policy, **{k: value for k, (value, _) in fill.items()})
    return replace(d, policy=policy, learned={k: why for k, (_, why) in fill.items()})


def _goal(raw: dict[str, Any] | None, carbon: bool, path: Path) -> Goal | None:
    """[goal]: month_kgco2e above 0; at_risk between 0 and 1. It needs [carbon] to count."""
    if raw is None:
        return None
    if not carbon:
        raise ValueError(f"[goal] in {path} needs [carbon]: the goal is in kgCO2e")
    kg, risk = raw.get("month_kgco2e"), raw.get("at_risk", 0.9)
    if not isinstance(kg, int | float) or isinstance(kg, bool) or not math.isfinite(kg) or kg <= 0:
        raise ValueError(f"[goal] month_kgco2e in {path} must be a number above 0")
    if not isinstance(risk, int | float) or isinstance(risk, bool) or not 0 < risk < 1:  # nan fails
        raise ValueError(f"[goal] at_risk in {path} must be between 0 and 1, e.g. 0.9")
    return Goal(float(kg), float(risk))


def _tier(t: dict[str, Any]) -> Tier:
    if (effort := t["effort"]) not in get_args(Effort):
        raise ValueError(f"effort must be one of {', '.join(get_args(Effort))}, not {effort!r}")
    return Tier(**t)


def _tariff(t: dict[str, Any]) -> Tariff:
    if t["kind"] == "time_of_use":
        periods = tuple(Period(p["start"], p["rate"]) for p in t["periods"])
        return TimeOfUse(periods, fixed=t.get("fixed", 0.0))
    if t["kind"] != "block":
        raise ValueError(f"tariff kind must be 'block' or 'time_of_use', not {t['kind']!r}")
    schedules = tuple(
        Schedule(s.get("up_to"), tuple(Band(b.get("up_to"), b["rate"], b.get("fixed", 0.0))
                                       for b in s["bands"]))
        for s in t["schedules"]
    )  # fmt: skip
    month_lkr(1e9, schedules)  # a table that can't price a huge month raises now
    return schedules


def worth(cfg: Config, kwh: float, at: datetime, *, digits: int = 1) -> str:
    """kWh as the owner reads it, with LKR (the tariff at `at`) and kgCO2e when they are set:
    "0.900 kWh, LKR 40.1, 0.382 kgCO2e". One place, so every tool prices the same way."""
    parts = [f"{kwh:.{digits}f} kWh"]
    if isinstance(cfg.tariff, TimeOfUse):
        parts.append(f"LKR {kwh * tou_rate(cfg.tariff, at, tz=cfg.tz) / (1 - cfg.levy):.1f}")
    elif cfg.tariff:
        parts.append(f"LKR {saving_lkr(cfg.month_kwh, kwh, cfg.tariff, levy=cfg.levy):.1f}")
    if cfg.factor:
        parts.append(f"{kgco2e(kwh, cfg.factor):.{digits}f} kgCO2e")
    missing = [x for x, set_ in (("tariff", cfg.tariff), ("carbon factor", cfg.factor)) if not set_]
    return ", ".join(parts) + (f" (no {' or '.join(missing)} set)" if missing else "")
