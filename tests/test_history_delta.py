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
