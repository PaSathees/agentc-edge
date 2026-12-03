"""Two layers of access to a device (Phase 7 S3).

1. config.toml sets the most a device ever allows (none, advice or write): the hard ceiling,
   changed only on the hub.
2. The app can lower it per device ("do not touch this one for now"), kept in app.db. It can
   never raise it above the config.

`limited` gives the config with every device at the lower of the two. It is applied where
the config meets app.db: each web request, each jobs pass, and the CLI. So the agent, the
Planner, the Assistant and the Actuator all see the same, lowered access.

It also puts in the monthly goal the owner set in Settings (S6b), over config's [goal]. A goal
widens nothing: it needs [carbon] in config, and only changes what counts as on track.
"""

from dataclasses import replace
from sqlite3 import Connection

from wattsitter import config, prefs, store
from wattsitter.config import ACCESS, Config, Goal


def lower(a: str, b: str) -> str:
    """The more careful of two access levels."""
    return min(a, b, key=ACCESS.index)


def limited(cfg: Config, db: Connection, site_id: int) -> Config:
    """The config with each device's access lowered to the owner's limit in the app, and the
    owner's monthly goal from the app."""
    if (kg := prefs.goal_kg(db, site_id=site_id)) and cfg.factor:
        cfg = replace(cfg, goal=replace(cfg.goal, month_kg=kg) if cfg.goal else Goal(kg))
    found = store.access_limits(db, site_id=site_id)
    if not found:
        return cfg
    devices = dict(cfg.devices)
    for plug, mac in store.plug_macs(db, site_id=site_id).items():
        if (level := found.get(mac)) is not None:
            d = config.device(cfg, plug)
            devices[plug] = replace(d, access=lower(d.access, level))
    return replace(cfg, devices=devices)
