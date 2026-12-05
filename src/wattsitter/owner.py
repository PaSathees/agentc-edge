"""The owner loop's rules: when a question may reach the owner, and what a tap does (FR-36).

Code only, no AI. Quiet hours hold small night questions until they end (the owner sets
them in Settings; NIGHT by default); a tap on "that's normal" becomes a habit with a scope code
builds from the signal, shown back to the owner.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from wattsitter.house import Habit

QUIET_FROM, QUIET_TO = time(23, 30), time(7, 0)  # night: ask only above night_wake_w
DAY_WINDOW = timedelta(hours=3)  # a habit from a daytime signal covers this long
WEEK = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@dataclass(frozen=True)
class Quiet:
    """Quiet hours, from start to end; over midnight when start is later than end. Off: they
    never hold, so notifications come at any time."""

    start: time
    end: time
    on: bool = True

    def holds(self, at: time) -> bool:
        if not self.on:
            return False
        if self.start > self.end:
            return at >= self.start or at < self.end
        return self.start <= at < self.end

    def __str__(self) -> str:
        return f"{self.start:%H:%M}-{self.end:%H:%M}"

    @classmethod
    def parse(cls, text: str) -> "Quiet":
        """ "22:00-06:30". Start and end must differ."""
        try:
            start, end = (time.fromisoformat(t) for t in text.split("-"))
        except ValueError:
            raise ValueError(f"quiet hours as HH:MM-HH:MM, not {text!r}") from None
        if start == end or len(text) != 11:  # noqa: PLR2004 (HH:MM-HH:MM)
            raise ValueError(f"quiet hours as HH:MM-HH:MM, two different times, not {text!r}")
        return cls(start, end)


NIGHT = Quiet(QUIET_FROM, QUIET_TO)  # the default quiet hours


@dataclass(frozen=True)
class Choice:
    label: str
    does: str  # one of agent.DOES
    off: str | None = None  # set_timer only
    on: str | None = None
    days: str | None = None


@dataclass(frozen=True)
class Decision:
    action: str  # one of agent.ACTIONS
    text: str
    choices: tuple[Choice, ...] = ()


@dataclass(frozen=True)
class Question:
    id: int
    event_id: int
    plug_mac: str
    decision: Decision  # action ask (propose only in rows from before ADR-010)
    status: str  # open, answered or expired
    send_at: datetime  # when it may reach the owner (UTC)
    answer: int | None = None  # the choice picked, from 1


@dataclass(frozen=True)
class Outcome:
    """What came of one signal."""

    event_id: int
    device: str
    decision: Decision | None  # None: skipped by code, or no decision passed the checks
    why: str  # skipped or dropped: why; asked: when it reaches the owner; else ""
    looked: bool = True  # False: code skipped it, no model call
    question_id: int | None = None
    habit_id: int | None = None  # the habit that explained it, so code skipped it


def held_for_morning(q: Question, *, tz: str, hours: Quiet = NIGHT) -> bool:
    """Did this question come up in quiet hours and wait for their end? (A reminder is never
    due at exactly that second.)"""
    return hours.on and q.send_at.astimezone(ZoneInfo(tz)).time() == hours.end


def quiet(local: datetime) -> bool:
    """Is it night: 23:30 to 07:00? (The habit's shape keeps this fixed window.)"""
    return NIGHT.holds(local.time())


def send_at(local: datetime, watts: float, *, night_wake_w: float, hours: Quiet = NIGHT
            ) -> datetime:  # fmt: skip
    """When a question may reach the owner: now, or when quiet hours end if it is quiet and
    the device draws night_wake_w or less. Waking someone for 5 W is worse than the waste."""
    if not hours.holds(local.time()) or watts > night_wake_w:
        return local
    end = local.replace(hour=hours.end.hour, minute=hours.end.minute, second=0, microsecond=0)
    return end if end > local else end + timedelta(days=1)


def habit(device: str, start: datetime) -> Habit:
    """The habit a "that's normal" tap saves for a signal that started at `start` (local).

    From the start of its hour, on that weekday: to 07:00 for a night signal, else for
    DAY_WINDOW. Too wide hides waste; too narrow keeps asking.
    """
    begin = start.replace(minute=0, second=0, microsecond=0)
    if quiet(start):
        end = begin.replace(hour=QUIET_TO.hour)
        if start.time() >= QUIET_FROM:
            end += timedelta(days=1)
    else:
        end = begin + DAY_WINDOW
    days = "".join("1" if d == (begin.weekday() + 1) % 7 else "0" for d in range(7))
    text = f"{device} is normal on {WEEK[begin.weekday()]}s, {begin:%H:%M} to {end:%H:%M}"
    return Habit(text, days, f"{begin:%H:%M}", f"{end:%H:%M}", "tap")
