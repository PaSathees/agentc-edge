from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from wattsitter.calc import Period, TimeOfUse, tou_rate

COLOMBO = ZoneInfo("Asia/Colombo")
# Made-up round rates with Sri Lanka's three periods; off-peak runs past midnight to 05:30
TOU = TimeOfUse((Period("05:30", 30), Period("18:30", 60), Period("22:30", 20)), fixed=500)


def local(day, hhmm):
    """A Colombo time on 2026-11-<day>, as the UTC time the meter stores."""
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 11, day, h, m, tzinfo=COLOMBO).astimezone(UTC)


@pytest.mark.parametrize(
    ("hhmm", "rate"),
    [
        ("05:30", 30),  # a period starts on its first minute
        ("12:00", 30),
        ("18:29", 30),
        ("18:30", 60),
        ("23:00", 20),
        ("02:00", 20),  # before the first start: still last night's off-peak
    ],
)
def test_rate_by_time_of_day(hhmm, rate):
    assert tou_rate(TOU, local(3, hhmm), tz="Asia/Colombo") == rate


def test_the_order_periods_are_listed_in_does_not_matter():
    shuffled = TimeOfUse(TOU.periods[::-1], fixed=500)
    assert tou_rate(shuffled, local(3, "02:00"), tz="Asia/Colombo") == 20
