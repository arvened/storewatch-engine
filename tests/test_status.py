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
