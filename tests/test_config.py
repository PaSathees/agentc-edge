import os
from pathlib import Path

import pytest

from wattsitter import config
from wattsitter.calc import Band, Factor, Period, Schedule, TimeOfUse
from wattsitter.config import Budget, Device, Rule, Tier
from wattsitter.policy import DEFAULT

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"

TOU = """
[site]
name = "home"
tz = "Asia/Colombo"
month_kwh = 200

[carbon]
id = "grid-2025"
factor = 0.5
source = "Example Energy Balance 2025"
valid_from = "2025-01-01"

[plugs]
"Plug-2" = "192.0.2.12"

[tariff]
kind = "time_of_use"
source = "Example"
fixed = 500.0
periods = [{ start = "05:30", rate = 30.0 }, { start = "18:30", rate = 60.0 }]
"""


def write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def test_the_example_config_loads():  # keeps the committed example valid
    c = config.load(EXAMPLE)
    assert (c.site, c.tz) == ("home", "Asia/Colombo")
    assert c.plugs == {"Plug-1": "192.0.2.11", "Plug-2": "192.0.2.12"}
    assert c.tariff_source == "Example tariff, not real rates"
    assert isinstance(c.tariff, tuple)  # block: a tuple of schedules
    assert c.tariff[0] == Schedule(60, (Band(30, 10.0, 100.0), Band(60, 20.0, 200.0)))
    assert c.tariff[1].bands[-1] == Band(None, 50.0, 500.0)  # no up_to = no limit
    assert c.levy == 0.025
    assert c.month_kwh == 150
    assert c.factor is not None and c.factor.value == 0.4242


def test_paths_are_relative_to_the_config_file():
    c = config.load(EXAMPLE)
    assert c.app_db == EXAMPLE.parent / "app.db"
    assert c.energy_db == EXAMPLE.parent / "energy.db"


def test_time_of_use_tariff(tmp_path):
    c = config.load(write(tmp_path, TOU))
    assert c.tariff == TimeOfUse((Period("05:30", 30.0), Period("18:30", 60.0)), fixed=500.0)
    assert c.app_db == tmp_path / "app.db"  # [paths] left out: defaults beside the file


def test_house_units_and_grid_factor(tmp_path):
    c = config.load(write(tmp_path, TOU))
    assert c.month_kwh == 200
    assert c.factor == Factor("grid-2025", 0.5, "Example Energy Balance 2025", "2025-01-01")
    assert c.levy == 0.0  # no levy given: none


def test_unknown_tariff_kind_is_refused(tmp_path):
    with pytest.raises(ValueError, match="block"):
        config.load(write(tmp_path, TOU.replace('"time_of_use"', '"flat"')))


def test_a_block_table_that_cannot_price_every_month_fails_at_load(tmp_path):
    text = EXAMPLE.read_text().replace("    { rate = 50.0, fixed = 500.0 },\n", "")
    with pytest.raises(ValueError, match="no limit"):
        config.load(write(tmp_path, text))


def test_unknown_time_zone_fails_at_load(tmp_path):
    with pytest.raises(ValueError, match="time zone"):
        config.load(write(tmp_path, TOU.replace("Asia/Colombo", "Asia/Nowhere")))


def test_model_tiers_and_caps():
    c = config.load(EXAMPLE)
    assert c.tiers["small"] == Tier("claude-haiku-5-5", 0.10, 0.50, "low")
    assert c.tiers["mid"] == Tier("claude-sonnet-5-5", 2.0, 10.0, "medium")
    assert c.budget == Budget(month_usd=3.0, run_usd=0.05)


def test_without_an_llm_section_the_defaults_apply(tmp_path):
    c = config.load(write(tmp_path, TOU))
    assert (c.tiers, c.budget) == (config.TIERS, config.BUDGET)


def test_the_caps_can_be_changed(tmp_path):
    c = config.load(write(tmp_path, TOU + "\n[llm]\nmonth_usd = 2.0\nrun_usd = 0.01\n"))
    assert c.budget == Budget(month_usd=2.0, run_usd=0.01)


def test_one_tier_can_be_changed_alone(tmp_path):
    small = '\n[llm.tiers.small]\nmodel = "other"\nusd_in = 1.0\nusd_out = 5.0\neffort = "high"\n'
    c = config.load(write(tmp_path, TOU + small))
    assert c.tiers == {"small": Tier("other", 1.0, 5.0, "high"), "mid": config.TIERS["mid"]}


def test_an_unknown_effort_fails_on_load(tmp_path):
    small = '\n[llm.tiers.small]\nmodel = "m"\nusd_in = 1.0\nusd_out = 5.0\neffort = "huge"\n'
    with pytest.raises(ValueError, match="effort must be one of low, medium, high, xhigh, max"):
        config.load(write(tmp_path, TOU + small))


def test_devices_with_access_and_rules():
    c = config.load(EXAMPLE)
    rule = Rule("latest_off", "01:00", hard=False, text="Desk 2 may run until 01:00")
    assert config.device(c, "Plug-1") == Device("Desk 2", "advice", tuple(range(9, 17)), (rule,))
    assert config.device(c, "Plug-2") == Device("3D printer", access="none")


def test_a_plug_not_listed_is_a_device_of_its_own_name(tmp_path):
    c = config.load(write(tmp_path, TOU))
    assert config.device(c, "Plug-2") == Device("Plug-2", "advice", tuple(range(9, 17)), ())


def test_a_device_can_use_other_slots(tmp_path):
    text = TOU + '\n[devices."Plug-2"]\nname = "TV"\nslots = [15, 16]\n'
    assert config.device(config.load(write(tmp_path, text)), "Plug-2").slots == (15, 16)


@pytest.mark.parametrize("slots", ["[9, 9]", "[0, 9]", "[9, 17]", '["9"]'])
def test_slots_must_be_different_and_1_to_16(tmp_path, slots):
    text = TOU + f'\n[devices."Plug-2"]\nname = "TV"\nslots = {slots}\n'
    with pytest.raises(ValueError, match="slots must be different numbers from 1 to 16"):
        config.load(write(tmp_path, text))


def test_an_unknown_access_fails_on_load(tmp_path):
    text = TOU + '\n[devices."Plug-2"]\nname = "TV"\naccess = "full"\n'
    with pytest.raises(ValueError, match="access must be one of none, advice, write"):
        config.load(write(tmp_path, text))


# thresholds: the site's [policy], then each device's own


def test_without_a_policy_section_the_defaults_apply(tmp_path):
    c = config.load(write(tmp_path, TOU))
    assert c.policy == DEFAULT and config.device(c, "Plug-2").policy == DEFAULT


def test_the_site_policy_reaches_every_device(tmp_path):
    text = TOU + '\n[policy]\nnight_wake_w = 16\n[devices."Plug-1"]\nname = "TV"\n'
    c = config.load(write(tmp_path, text))
    assert config.device(c, "Plug-1").policy.night_wake_w == 16  # listed
    assert config.device(c, "Plug-2").policy.night_wake_w == 16  # not listed


def test_a_device_policy_sits_on_top_of_the_site_one(tmp_path):
    text = TOU + '\n[policy]\nnight_wake_w = 16\n[devices."Plug-1"]\nname = "TV"\n'
    text += '[devices."Plug-1".policy]\nmore_w = 20\n'
    p = config.device(config.load(write(tmp_path, text)), "Plug-1").policy
    assert (p.night_wake_w, p.more_w) == (16, 20)


def test_a_policy_typo_fails_on_load_and_says_where(tmp_path):
    text = TOU + '\n[devices."Plug-1"]\nname = "TV"\n[devices."Plug-1".policy]\nmore_ww = 20\n'
    with pytest.raises(ValueError, match=r'\[devices."Plug-1".policy\]: unknown policy more_ww'):
        config.load(write(tmp_path, text))


# learned values fill in only what the owner did not set (B3b)

LEARNED = {"use_w": (12.0, "learned: half way"), "night_wake_w": (20.0, "learned: x")}


def test_learned_values_fill_in_and_say_why(tmp_path):
    d = config.device(config.load(write(tmp_path, TOU)), "Plug-2", LEARNED)
    assert (d.policy.use_w, d.policy.night_wake_w) == (12.0, 20.0)
    assert d.learned == {"use_w": "learned: half way", "night_wake_w": "learned: x"}


def test_the_owner_beats_what_was_learned(tmp_path):
    text = TOU + '\n[policy]\nnight_wake_w = 16\n[devices."Plug-1"]\nname = "TV"\n'
    text += '[devices."Plug-1".policy]\nuse_w = 5\n'
    c = config.load(write(tmp_path, text))
    d = config.device(c, "Plug-1", LEARNED)
    assert (d.policy.use_w, d.policy.night_wake_w, d.learned) == (5, 16, {})
    assert config.device(c, "Plug-2", LEARNED).policy.night_wake_w == 16  # site beats learned too


# the smallest config (3d2): [site] and [plugs] only


MINIMAL = '[site]\nname = "home"\ntz = "Asia/Colombo"\n\n[plugs]\n"Plug-1" = "192.0.2.11"\n'


def test_must_run_in_config_is_yes_or_no(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL + '\n[devices."Plug-1"]\nname = "Fridge"\nmust_run = true\n')
    assert config.device(config.load(path), "Plug-1").must_run
    path.write_text(MINIMAL + '\n[devices."Plug-1"]\nname = "Fridge"\nmust_run = "yes"\n')
    with pytest.raises(ValueError, match="must_run is true or false"):
        config.load(path)


def test_site_and_plugs_are_enough(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    c = config.load(path)
    assert (c.tariff, c.factor, c.month_kwh, c.owner) == (None, None, 0.0, None)
    assert c.app_db == tmp_path / "app.db"


def test_the_data_folder_can_be_set_apart(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    monkeypatch.setenv("WATTSITTER_DATA", "/data")
    c = config.load(path)
    assert (c.app_db, c.energy_db) == (Path("/data/app.db"), Path("/data/energy.db"))


def test_month_kwh_under_site_still_counts(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(TOU)
    assert config.load(path).month_kwh == 200


@pytest.mark.parametrize(
    ("hub", "inbox", "ntfy"),
    [("http://192.0.2.50/", "http://192.0.2.50:8765", "http://192.0.2.50:8090"),
     ("https://hub.example.ts.net", "https://hub.example.ts.net", "https://hub.example.ts.net:8443")],
)  # fmt: skip
def test_the_phone_settings_come_from_wattsitter_hub(monkeypatch, hub, inbox, ntfy):
    monkeypatch.setenv("WATTSITTER_HUB", hub)
    o = config.owner()
    assert o is not None and (o.inbox_url, o.phone_ntfy, o.topic) == (inbox, ntfy, "")


def test_the_secret_file_is_made_once_and_only_the_owner_can_read_it(tmp_path, monkeypatch):
    monkeypatch.delenv("WATTSITTER_SECRET", raising=False)
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    c = config.load(path)
    first = config.secret(c)
    assert len(first) == 64 and config.secret(c) == first
    assert oct((tmp_path / "secret").stat().st_mode)[-3:] == "600"


def test_the_secret_file_appears_whole_and_a_race_takes_the_first_key(tmp_path, monkeypatch):
    """S18: the file is written first, then put in place in one step, so another service
    never reads it empty. If one got there first, its key is the key."""
    monkeypatch.delenv("WATTSITTER_SECRET", raising=False)
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    c = config.load(path)
    link = os.link

    def first_there(src, dst):
        assert len(Path(src).read_text()) == 64  # whole before it shows
        Path(dst).write_text("theirs")
        link(src, dst)

    monkeypatch.setattr(config.os, "link", first_there)
    assert config.secret(c) == "theirs"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.toml", "secret"]  # no temp left


def test_rates_per_kwh_come_from_the_tariff_and_the_carbon_factor():
    from dataclasses import replace

    cfg = config.load(EXAMPLE)
    r = config.rates(cfg)  # 150 kWh a month: the last unit is in the 50 LKR band, levy 2.5%
    assert r.lkr == pytest.approx(50 / 0.975) and r.kg == 0.4242
    assert config.rates(replace(cfg, tariff=None, factor=None)) == config.Rates(None, None)
    tou = TimeOfUse((Period("05:30", 30.0), Period("18:30", 60.0), Period("22:30", 20.0)))
    by_hours = (13 * 30 + 4 * 60 + 7 * 20) / 24  # each rate for the hours it runs
    assert config.rates(replace(cfg, tariff=tou, levy=0.0)).lkr == pytest.approx(by_hours)
    # the band the month sits in, never a fixed charge or the move to the next schedule
    for month, band in ((60, 20.0), (61, 40.0), (91, 50.0), (0, 10.0)):
        assert config.rates(replace(cfg, month_kwh=month)).lkr == pytest.approx(band / 0.975)


def test_a_secret_is_made_even_when_another_container_has_the_same_process_id(
    tmp_path, monkeypatch
):
    """Compose runs the jobs and the web app each as process 1, on one data folder. A temp
    file left by one, or made by both at once, must not stop the other making the key."""
    monkeypatch.delenv("WATTSITTER_SECRET", raising=False)
    path = tmp_path / "config.toml"
    path.write_text(MINIMAL)
    monkeypatch.setattr(config.os, "getpid", lambda: 1)
    (tmp_path / ".secret-1").write_text("left by a crash")
    assert len(config.secret(config.load(path))) == 64
