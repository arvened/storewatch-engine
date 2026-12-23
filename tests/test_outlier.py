"""Price outlier bound (tea, 23.12.2026): rows at >= 100x the old or previous price move to quarantine."""
import csv
import gzip
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "niche"))

import outlier  # noqa: E402

HEAD = ["market", "store_url", "store", "taken_at", "product_title", "variant_title", "handle",
        "price", "compare_at_price", "weight_g"]


def row(url, handle, price, old="", t="2026-12-23T02:00:00+00:00"):
    return ["tea", url, "S", t, handle.title(), "", handle, price, old, ""]


def write(path, rows, head=HEAD):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(rows)


def read(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        return next(r), list(r)


def test_split_old_price_and_previous_day():
    prev = {("https://a", "jump", "Jump", "", ""): 10.0}
    rows = [
        row("https://a", "box", "2.079e+16", "21.0"),   # the tea case: 10^15 x its old price
        row("https://a", "jump", "1000"),               # 100x yesterday
        row("https://a", "near", "2099", "21.0"),       # 99.95x old price: kept
        row("https://a", "sale", "19.0", "25.0"),       # ordinary
        row("https://a", "zero", "0", "21.0"),          # zero: not this bound's job
        row("https://a", "machine", "59900"),           # expensive but no old price, no yesterday: kept
    ]
    kept, held = outlier.split(HEAD, rows, prev, 100)
    assert [r[6] for r in held] == ["box", "jump"]
    assert [r[6] for r in kept] == ["near", "sale", "zero", "machine"]


def test_ambiguous_yesterday_is_not_compared(tmp_path):
    write(tmp_path / "2026-12-20.csv.gz", [row("https://a", "x", "1", t="2026-12-20T02:00:00+00:00"),
                                           row("https://a", "x", "5", t="2026-12-20T02:00:00+00:00")])
    prev = outlier.previous_prices(str(tmp_path / "2026-12-20.csv.gz"))
    assert prev[("https://a", "x", "X", "", "")] is None
    kept, held = outlier.split(HEAD, [row("https://a", "x", "500")], prev, 100)
    assert held == [] and len(kept) == 1


def test_main_moves_rows_and_appends_to_gate_quarantine(tmp_path):
    hist, quar = tmp_path / "history", tmp_path / "quarantine"
    hist.mkdir()
    quar.mkdir()
    write(hist / "2026-12-20.csv.gz", [row("https://a", "tea", "10", t="2026-12-20T02:00:00+00:00")])
    write(hist / "2026-12-23.csv.gz", [row("https://a", "tea", "11"), row("https://b", "box", "2.079e+16", "21.0")])
    # a quarantine file of the gate checklist already exists for the day
    write(quar / "2026-12-23.csv.gz", [["zero"] + row("https://c", "free", "0")], ["reason"] + HEAD)
    assert outlier.main([str(hist), str(quar), "2026-12-23", "--x", "100"]) == 0
    h, rows = read(hist / "2026-12-23.csv.gz")
    assert h == HEAD and [r[6] for r in rows] == ["tea"]
    qh, qrows = read(quar / "2026-12-23.csv.gz")
    assert qh == ["reason"] + HEAD
    assert [(r[0], r[7]) for r in qrows] == [("zero", "free"), ("outlier", "box")]


def test_nothing_held_leaves_files_untouched(tmp_path):
    hist, quar = tmp_path / "history", tmp_path / "quarantine"
    hist.mkdir()
    write(hist / "2026-12-23.csv.gz", [row("https://a", "tea", "11", "12")])
    before = (hist / "2026-12-23.csv.gz").read_bytes()
    assert outlier.main([str(hist), str(quar), "2026-12-23"]) == 0
    assert (hist / "2026-12-23.csv.gz").read_bytes() == before
    assert not quar.exists()
