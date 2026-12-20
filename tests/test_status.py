import datetime as dt
import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location(
    "status", pathlib.Path(__file__).resolve().parents[1] / "niche" / "status.py")
status = importlib.util.module_from_spec(spec)
spec.loader.exec_module(status)


def test_summary_marks_fresh_and_missing():
    reg = {"niches": [{"id": "a", "niche": "x"}, {"id": "b", "niche": "y"}, {"id": "off", "on": False}]}
    usage = {"a": {"2026-12-01": (60.0, 10, 3)}}
    coffee = {"pl": {"2026-11-30": (120.0, 5, 2)}}
    md, ok, total, missing = status.build(reg, usage, 3, dt.date(2026, 12, 1), coffee)
    assert (ok, total, missing) == (2, 3, ["b"])
    assert "| x | a | — | — | ✅ | 3 | 10 | 1 |" in md
    assert "| off |" not in md


def test_niche_collected_every_n_days_stays_fresh():
    reg = {"niches": [{"id": "q", "niche": "tea", "every": 3}, {"id": "d", "niche": "x"}]}
    usage = {"q": {"2026-12-17": (60.0, 10, 3)}, "d": {"2026-12-17": (60.0, 10, 3)}}
    md, ok, total, missing = status.build(reg, usage, 7, dt.date(2026, 12, 20))
    assert (ok, total, missing) == (1, 2, ["d"])
    md, ok, total, missing = status.build(reg, usage, 7, dt.date(2026, 12, 21))
    assert missing == ["q", "d"]


def test_switched_off_coffee_market_not_reported(tmp_path):
    import datetime as dt
    from niche import status
    today = dt.date(2026, 12, 14)
    coffee = {"pl": {"2026-12-14": (60, 10, 3)}, "pl-equip": {"2026-12-01": (60, 10, 3)}}
    md, ok, total, missing = status.build({"niches": []}, {}, 7, today, coffee, {"pl"})
    assert "pl-equip" not in md and missing == [] and (ok, total) == (1, 1)
    md, ok, total, missing = status.build({"niches": []}, {}, 7, today, coffee, None)
    assert missing == ["pl-equip"]
