"""Switch 31.12.2026: R2 is the main copy of the price history.

- with --primary r2 a git day that did not get into R2 makes the check fail;
- --prefix keeps a region (Americas: us/) in its own R2 folder;
- tools/hist_restore.py rebuilds days from R2 alone, equal to the git files.
"""
import os
import sys

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "niche"))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
sys.path.insert(0, HERE)

import history_delta as hd  # noqa: E402
import history_r2  # noqa: E402
import hist_restore  # noqa: E402
from test_history_delta import _fake_r2, day  # noqa: E402


def _three_days(h):
    h.mkdir(parents=True)
    day(h / "2026-12-29.csv.gz", "2026-12-29T02:00", [("a", "Dark", "5", "1"), ("b", "Milk", "4", "1")])
    day(h / "2026-12-30.csv.gz", "2026-12-30T02:00", [("a", "Dark", "5", "1"), ("b", "Milk", "4.5", "1")])
    day(h / "2026-12-31.csv.gz", "2026-12-31T02:00", [("a", "Dark", "5.2", "1"), ("c", "White", "3", "1")])


def _run(tmp_path, *extra):
    out = str(tmp_path / "status.md")
    rc = history_r2.main(["--history", str(tmp_path / "hist"), "--niches", "choco", "--out", out, *extra])
    return rc, open(out, encoding="utf-8").read()


def test_primary_r2_clean_run(tmp_path, monkeypatch):
    _fake_r2(tmp_path, monkeypatch)
    _three_days(tmp_path / "hist" / "choco")
    rc, text = _run(tmp_path, "--primary", "r2")
    assert rc == 0
    assert "R2 — основная копия" in text and "ВСЁ СОВПАЛО" in text


def test_primary_r2_missing_day_fails(tmp_path, monkeypatch):
    store = _fake_r2(tmp_path, monkeypatch)
    _three_days(tmp_path / "hist" / "choco")
    monkeypatch.setattr(history_r2, "LIMIT", 0)   # nothing fits: no day reaches R2
    rc, text = _run(tmp_path, "--primary", "r2")
    assert rc == 1 and "нет в R2" in text and "ЕСТЬ РАСХОЖДЕНИЯ" in text
    assert not (store / "hist" / "choco" / "base").exists()
    # the old mode only notes it (behaviour before the switch is kept)
    rc, text = _run(tmp_path)
    assert rc == 0 and "нет в R2" in text


def test_prefix_keeps_region_apart(tmp_path, monkeypatch):
    store = _fake_r2(tmp_path, monkeypatch)
    _three_days(tmp_path / "hist" / "choco")
    rc, _ = _run(tmp_path, "--prefix", "us/")
    assert rc == 0
    assert (store / "us" / "hist" / "choco" / "manifest.json").exists()
    assert not (store / "hist").exists()


def test_restore_equals_git(tmp_path, monkeypatch):
    _fake_r2(tmp_path, monkeypatch)
    h = tmp_path / "hist" / "choco"
    _three_days(h)
    assert _run(tmp_path, "--primary", "r2")[0] == 0
    out = tmp_path / "restored"
    files = hist_restore.restore("choco", str(out))
    assert len(files) == 3
    for f in files:
        assert hd.same(f, str(h / os.path.basename(f)))
    one = hist_restore.restore("choco", str(tmp_path / "one"), day="2026-12-30")
    assert [os.path.basename(f) for f in one] == ["2026-12-30.csv.gz"]
    assert hd.same(one[0], str(h / "2026-12-30.csv.gz"))
