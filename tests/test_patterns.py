"""Patterns (Phase 7 S7): the stats behind the desktop charts, on known numbers.

Each test feeds plain numbers or a few quarter hours and checks the result by hand.
"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from wattsitter import patterns

COLOMBO = ZoneInfo("Asia/Colombo")


def at(day, hhmm, zone=COLOMBO):
    """A local time on a November 2026 day, as UTC (how energy.db keeps it)."""
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 11, day, h, m, tzinfo=zone).astimezone(UTC)


# percentiles


def test_a_percentile_is_linear_between_the_two_nearest_ranks():
    values = [10.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 1.0]  # any order
    assert patterns.percentile(values, 10) == pytest.approx(1.9)
    assert patterns.percentile(values, 50) == pytest.approx(5.5)
    assert patterns.percentile(values, 90) == pytest.approx(9.1)
    assert patterns.percentile(values, 0) == 1.0 and patterns.percentile(values, 100) == 10.0
    assert patterns.percentile([7.0], 90) == 7.0


def test_a_percentile_of_nothing_is_an_error():
    with pytest.raises(ValueError):
        patterns.percentile([], 50)


# quarter hours to days


def test_a_digest_adds_plugs_per_quarter_and_counts_who_answered():
    q = at(2, "10:00")
    d = patterns.digest([("Plug-1", q, 40.0), ("Plug-2", q, 20.0),
                         ("Plug-1", q + timedelta(minutes=15), 60.0)], COLOMBO)  # fmt: skip
    assert d.house == {q: (60.0, 2), q + timedelta(minutes=15): (60.0, 1)}
    # kWh = mean W x a quarter hour: (40 + 60) W x 0.25 h = 25 Wh
    assert d.kwh == {date(2026, 11, 2): {"Plug-1": 0.025, "Plug-2": 0.005}}


def test_local_midnight_splits_the_days_not_utc_midnight():
    late, early = at(2, "23:45"), at(3, "00:00")  # 18:15 and 18:30 UTC: one UTC day
    d = patterns.digest([("Plug-1", late, 400.0), ("Plug-1", early, 800.0)], COLOMBO)
    assert d.kwh == {date(2026, 11, 2): {"Plug-1": 0.1}, date(2026, 11, 3): {"Plug-1": 0.2}}
    hours = patterns.hourly(d.house, COLOMBO)
    assert hours == {date(2026, 11, 2): {23: 400.0}, date(2026, 11, 3): {0: 800.0}}


def test_a_merge_keeps_both_parts():
    a = patterns.digest([("Plug-1", at(2, "10:00"), 40.0)], COLOMBO)
    b = patterns.digest([("Plug-2", at(3, "10:00"), 20.0)], COLOMBO)
    m = patterns.merge(a, b)
    assert set(m.house) == {at(2, "10:00"), at(3, "10:00")}
    assert set(m.kwh) == {date(2026, 11, 2), date(2026, 11, 3)}


def test_an_hour_is_the_mean_of_its_quarters():
    house = {at(2, "09:00"): (10.0, 1), at(2, "09:15"): (30.0, 1), at(2, "10:00"): (5.0, 1)}
    assert patterns.hourly(house, COLOMBO) == {date(2026, 11, 2): {9: 20.0, 10: 5.0}}


# 1. today vs usual


def history(hour, values):
    """One value at `hour` on each of the days before 30 Nov, newest last."""
    return {date(2026, 11, 29 - n): {hour: w} for n, w in enumerate(reversed(values))}


def test_the_band_is_the_10th_to_90th_percentile_with_the_median():
    days = history(3, [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0])
    b = patterns.band(days, {3: 50.0}, done=24)
    low, mid, high = b.hours[3] or (0, 0, 0)
    assert (low, mid, high) == pytest.approx((19.0, 55.0, 91.0))
    assert b.hours[4] is None and b.days == 10 and b.outside == []


def test_finished_hours_outside_the_band_are_marked_above_or_below():
    days = {date(2026, 11, 20 + n): {3: 10.0, 4: 50.0} for n in range(7)}
    b = patterns.band(days, {3: 30.0, 4: 20.0, 5: 99.0}, done=5)
    assert b.outside == [(3, "above"), (4, "below")]  # 05:00 is not over yet: not marked


def test_an_hour_needs_7_days_for_a_band():
    b = patterns.band(history(3, [10.0] * 6), {3: 90.0}, done=24)
    assert b.hours[3] is None and b.outside == [] and b.days == 6


def test_no_history_gives_no_band():
    b = patterns.band({}, {}, done=0)
    assert b.hours == [None] * 24 and b.days == 0 and b.outside == []


# 2. weekday by hour


def test_the_heatmap_averages_each_weekday_and_hour():
    days = {date(2026, 11, 2): {9: 100.0}, date(2026, 11, 9): {9: 200.0},  # two Mondays
            date(2026, 11, 8): {20: 50.0}}  # a Sunday  # fmt: skip
    grid = patterns.heatmap(days)
    assert grid[0][9] == 150.0 and grid[6][20] == 50.0
    assert grid[1][9] is None and len(grid) == 7 and all(len(row) == 24 for row in grid)


# 3. who uses the most


def test_the_share_is_sorted_with_the_top_5_and_the_others():
    kwh = {"A": 6.0, "F": 0.1, "B": 2.0, "C": 1.0, "D": 0.5, "E": 0.3, "G": 0.1}
    got = patterns.share(kwh)
    assert [(s.plug, s.others) for s in got] == [
        ("A", 0), ("B", 0), ("C", 0), ("D", 0), ("E", 0), ("", 2)]  # fmt: skip
    assert [s.part for s in got] == pytest.approx([0.6, 0.2, 0.1, 0.05, 0.03, 0.02])
    assert got[-1].kwh == pytest.approx(0.2)


def test_six_plugs_show_by_name_not_as_one_other():
    got = patterns.share({"A": 5.0, "B": 1.0, "C": 1.0, "D": 1.0, "E": 1.0, "F": 1.0})
    assert [s.plug for s in got] == ["A", "B", "C", "D", "E", "F"]


def test_no_energy_gives_no_share():
    assert patterns.share({}) == [] and patterns.share({"A": 0.0}) == []


def test_half_says_how_many_plugs_use_half_the_energy():
    assert patterns.half(patterns.share({"A": 6.0, "B": 4.0})) == 1
    assert patterns.half(patterns.share({"A": 3.0, "B": 3.0, "C": 3.0, "D": 1.0})) == 2
    assert patterns.half([]) == 0
    spread = {p: 1.0 for p in "ABCDEFGHIJKL"}  # the top 5 are 5 of 12: half needs others
    assert patterns.half(patterns.share(spread)) == 0


def test_a_new_plug_takes_its_small_part():
    kwh = patterns.digest([("Plug-1", at(1, "10:00"), 400.0), ("Plug-9", at(2, "10:00"), 40.0)],
                          COLOMBO).kwh  # fmt: skip
    total = patterns.plug_kwh(kwh)
    assert total == pytest.approx({"Plug-1": 0.1, "Plug-9": 0.01})


# 4. energy per day


def month(values, start=1):
    return {date(2026, 11, start + n): v for n, v in enumerate(values)}


def test_a_day_above_the_mean_plus_2_spreads_is_flagged():
    d = patterns.per_day(month([4.0] * 9 + [8.0]))  # mean 4.4, spread 1.26, line 6.93
    assert d.mean == pytest.approx(4.4) and d.spread == pytest.approx(1.2649, abs=1e-4)
    assert d.flagged == [date(2026, 11, 10)] and d.full == 10


def test_the_7_day_average_starts_on_the_7th_day():
    d = patterns.per_day(month([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]))
    assert d.average[:6] == [None] * 6
    assert d.average[6:] == pytest.approx([4.0, 5.0])


def test_the_7_day_average_counts_dates_not_rows():
    d = patterns.per_day({**month([1.0] * 7), **month([8.0, 8.0], start=12)})  # 8 to 11 Nov: none
    assert d.average[6] == 1.0
    # 6 to 12 Nov holds 6, 7 and 12 Nov: (1 + 1 + 8) / 3; by rows it would be 7 values
    assert d.average[7:] == pytest.approx([10 / 3, 17 / 3])


def test_a_day_is_full_with_90_of_its_96_quarters():
    rows = [("Plug-1", at(2, "00:00") + timedelta(minutes=15 * n), 10.0) for n in range(90)]
    rows += [("Plug-2", at(2, "00:00"), 10.0), ("Plug-1", at(3, "00:00"), 10.0)]
    d = patterns.digest(rows, COLOMBO)
    assert d.quarters == {date(2026, 11, 2): 90, date(2026, 11, 3): 1}
    assert d.full_days() == {date(2026, 11, 2)}
    assert patterns.merge(d, patterns.Digest()).quarters == d.quarters


def test_fewer_than_7_days_flag_nothing():
    d = patterns.per_day(month([4.0, 4.0, 4.0, 9.0, 4.0, 4.0]))
    assert d.flagged == [] and d.full == 6 and d.average == [None] * 6
    assert d.mean == pytest.approx(29 / 6)


def test_no_days_gives_no_mean():
    d = patterns.per_day({})
    assert (d.mean, d.spread, d.flagged, d.full) == (None, None, [], 0)


def test_one_day_has_a_mean_but_no_spread():
    d = patterns.per_day(month([4.0]))
    assert d.mean == 4.0 and d.spread is None


def test_a_missing_day_is_a_gap_not_a_zero():
    d = patterns.per_day({date(2026, 11, 1): 4.0, date(2026, 11, 3): 4.0})
    assert d.mean == 4.0 and [day for day, _ in d.kwh] == [date(2026, 11, 1), date(2026, 11, 3)]


# 5. standby floor


def quarters(day, watts, plugs=1, start="02:00"):
    """House quarter hours from `start` on a night: one value each, `plugs` answered."""
    t = at(day, start)
    return {t + timedelta(minutes=15 * n): (w, plugs) for n, w in enumerate(watts)}


def test_a_nights_floor_is_its_lowest_quarter_from_2_to_5():
    house = {**quarters(2, [30.0] * 12), **quarters(2, [5.0], start="01:45"),  # before 02:00
             **quarters(2, [4.0], start="05:00"), **quarters(3, [25.0] * 11 + [22.0])}  # fmt: skip
    assert patterns.nights(house, COLOMBO) == {date(2026, 11, 2): 30.0, date(2026, 11, 3): 22.0}


def test_a_plug_that_dropped_out_does_not_fake_a_low():
    house = {**quarters(2, [30.0] * 12, plugs=2), **quarters(2, [8.0], plugs=1, start="03:00")}
    assert patterns.nights(house, COLOMBO) == {date(2026, 11, 2): 30.0}


def test_a_night_needs_half_its_quarters():
    house = {**quarters(2, [30.0] * 5), **quarters(3, [30.0] * 6)}
    assert patterns.nights(house, COLOMBO) == {date(2026, 11, 3): 30.0}


def test_the_floor_is_the_median_night_and_what_it_costs():
    f = patterns.floor(month([20.0, 26.0, 24.0]))
    assert f is not None and f.median == 24.0 and f.rise is None
    assert f.kwh_month == pytest.approx(17.28)  # 24 W x 24 h x 30 days


def test_a_rise_is_3_nights_above_the_earlier_median():
    f = patterns.floor(month([20.0] * 7 + [40.0, 41.0, 39.0]))
    assert f is not None and f.rise == 20.0


def test_no_rise_when_one_of_the_3_nights_is_normal():
    f = patterns.floor(month([20.0] * 7 + [40.0, 22.0, 39.0]))
    assert f is not None and f.rise is None


def test_a_rise_needs_7_earlier_nights():
    f = patterns.floor(month([20.0] * 6 + [40.0, 41.0, 39.0]))
    assert f is not None and f.rise is None


def test_no_nights_gives_no_floor():
    assert patterns.floor({}) is None


# scales


def test_a_scale_rounds_up_to_a_nice_top_with_3_steps():
    assert patterns.scale(140.0) == (150.0, [50.0, 100.0, 150.0])
    assert patterns.scale(7.1) == (7.5, [2.5, 5.0, 7.5])  # steps of 1, 2, 2.5 or 5
    assert patterns.scale(0.0) == (1.0, [])
