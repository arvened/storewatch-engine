"""Price history as changes only: a day rebuilt from base + deltas equals the original."""
import csv
import gzip
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "niche"))

import history_delta as hd  # noqa: E402
import history_r2  # noqa: E402

HEAD = ["market", "store_url", "store", "taken_at", "product_title", "price", "available"]


def day(path, t, rows):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEAD)
        for r in rows:
            w.writerow(["tea", r[0], "S", t] + list(r[1:]))
    return str(path)


def test_rebuild_equals_original_with_duplicates_and_removals(tmp_path):
    d1 = day(tmp_path / "1.csv.gz", "2026-12-01T02:00", [("a", "Tea, green", "9.5", "1"), ("a", "Tea, green", "9.5", "1"),
                                                         ("b", "Pu-erh", "20", "1"), ("b", "Gone", "3", "0")])
    d2 = day(tmp_path / "2.csv.gz", "2026-12-02T02:10", [("a", "Tea, green", "9.5", "1"), ("a", "Tea, green", "9.9", "1"),
                                                         ("b", "Pu-erh", "20", "0"), ("c", "New", "1", "1")])
    d3 = day(tmp_path / "3.csv.gz", "2026-12-03T02:20", [("a", "Tea, green", "9.9", "1"), ("c", "New", "1", "1")])
    x2, x3 = str(tmp_path / "2.d"), str(tmp_path / "3.d")
    assert hd.make(d1, d2, x2) == (3, 3, 4)  # one of two equal rows, the old stock row and the gone product
    hd.make(d2, d3, x3)
    hd.rebuild(d1, [x2], str(tmp_path / "r2.csv.gz"))
    hd.rebuild(d1, [x2, x3], str(tmp_path / "r3.csv.gz"))
    assert hd.same(str(tmp_path / "r2.csv.gz"), d2)
    assert hd.same(str(tmp_path / "r3.csv.gz"), d3)
    assert not hd.same(str(tmp_path / "r3.csv.gz"), d2)


def test_plan_kind():
    assert history_r2.plan_kind("2026-12-02", None, None) == "base"
    assert history_r2.plan_kind("2026-12-05", "2026-12-02", "2026-12-02") == "delta"
    assert history_r2.plan_kind("2026-12-05", "2026-12-02", "2026-12-01") == "base"   # hole in R2
    assert history_r2.plan_kind("2027-01-01", "2026-12-31", "2026-12-31") == "base"   # new month


def _fake_r2(tmp_path, monkeypatch):
    """A local folder that behaves like r2.sh put/get/ls."""
    store = tmp_path / "r2"
    store.mkdir()
    sh = tmp_path / "fake_r2.sh"
    sh.write_text(
        '#!/usr/bin/env bash\nS="%s"\ncase "$1" in\n'
        '  put) mkdir -p "$S/$(dirname "$3")"; cp "$2" "$S/$3";;\n'
        '  get) [ -f "$S/$2" ] || exit 1; cp "$S/$2" "$3";;\n'
        '  ls) cd "$S" || exit 1; find "$2" -type f 2>/dev/null | while read -r k; do '
        'echo "2026-12-22 00:00:00 $(stat -c %%s "$k") $k"; done;;\n'
        '  total) echo 0;;\nesac\n' % store, encoding="utf-8")
    monkeypatch.setattr(history_r2, "R2", str(sh))
    return store


def test_rewritten_git_day_is_stored_again(tmp_path, monkeypatch):
    # 21.12.2026: a retry rewrote an already stored day in git; R2 kept the old one and every
    # later day rebuilt from R2 differed from git. The day must be stored again.
    _fake_r2(tmp_path, monkeypatch)
    h = tmp_path / "hist" / "choco"
    h.mkdir(parents=True)
    day(h / "2026-12-20.csv.gz", "2026-12-20T02:00", [("a", "Dark", "5", "1"), ("b", "Milk", "4", "1")])
    day(h / "2026-12-21.csv.gz", "2026-12-21T02:00", [("a", "Dark", "5", "1"), ("b", "Milk", "4.5", "1")])
    out = str(tmp_path / "status.md")
    run = lambda: history_r2.main(["--history", str(tmp_path / "hist"), "--niches", "choco", "--out", out])
    run()
    # the retry rewrites 21.12 with a later snapshot; 22.12 is collected after it
    day(h / "2026-12-21.csv.gz", "2026-12-21T14:00", [("a", "Dark", "5.2", "1"), ("b", "Milk", "4.5", "1"),
                                                     ("c", "White", "3", "1")])
    day(h / "2026-12-22.csv.gz", "2026-12-22T02:00", [("a", "Dark", "5.2", "1"), ("c", "White", "3", "1")])
    run()
    text = open(out, encoding="utf-8").read()
    assert "stored again" in text
    assert "ЕСТЬ РАСХОЖДЕНИЯ" not in text
