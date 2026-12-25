import csv
import gzip
import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location(
    "quarantine", pathlib.Path(__file__).resolve().parents[1] / "niche" / "quarantine.py")
q = importlib.util.module_from_spec(spec)
spec.loader.exec_module(q)

H = ["market", "store_url", "store", "taken_at", "product_title", "variant_title", "handle", "vendor",
     "product_type", "price", "compare_at_price", "available", "weight_g", "price_per_kg", "tags", "created_at"]


def row(shop, handle, price, day="2026-12-23", title="T", variant="V"):
    return ["n", shop, shop, f"{day}T03:00:00+00:00", title, variant, handle, "", "", str(price), "", "1",
            "", "", "", ""]


def write(path, rows):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(H)
        w.writerows(rows)


def read(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def test_reasons(tmp_path):
    h, qd = tmp_path / "h", tmp_path / "q"
    h.mkdir()
    prev = [row("s1", f"p{i}", 10, "2026-12-22") for i in range(30)] + [row("s2", "a", 10, "2026-12-22")]
    write(h / "2026-12-22.csv.gz", prev)
    today = ([row("s1", f"p{i}", 10) for i in range(25)]          # 25 of 30: no collapse
             + [row("s1", "p25", 0), row("s1", "p26", "n/a")]     # zero / not a number
             + [row("s1", "p27", 15), row("s1", "p28", 5.9)]      # +50% and -41%: jump
             + [row("s1", "p29", 13.9)]                           # +39%: fine
             + [row("s3", "x", 7, "2026-12-16")]                  # old snapshot repeated: stale
             + [row("s2", "a", 10)])
    write(h / "2026-12-23.csv.gz", today)
    assert q.main([str(h), str(qd), "2026-12-23", "--jumps", "move"]) == 0     # the pilot mode
    held = read(qd / "2026-12-23.csv.gz")
    assert held[0][0] == "reason" and held[0][1:] == H
    reasons = sorted(r[0] for r in held[1:])
    assert reasons == ["jump", "jump", "zero", "zero"]
    stale = list(csv.reader(open(qd / "2026-12-23-stale.csv")))
    assert stale == [["store_url", "taken_at", "rows"], ["s3", "2026-12-16T03:00:00+00:00", "1"]]
    valid = read(h / "2026-12-23.csv.gz")
    assert valid[0] == H and len(valid) - 1 == len(today) - 5      # stale counted, others moved


def test_default_flags_jumps_and_keeps_them(tmp_path):
    h, qd = tmp_path / "h", tmp_path / "q"
    h.mkdir()
    write(h / "2026-12-22.csv.gz", [row("s1", f"p{i}", 10, "2026-12-22") for i in range(30)])
    today = [row("s1", f"p{i}", 10) for i in range(28)] + [row("s1", "p28", 15), row("s1", "p29", 0)]
    write(h / "2026-12-23.csv.gz", today)
    q.main([str(h), str(qd), "2026-12-23"])
    held = read(qd / "2026-12-23.csv.gz")
    assert sorted(r[0] for r in held[1:]) == ["jump_flag", "zero"]
    valid = read(h / "2026-12-23.csv.gz")
    assert len(valid) - 1 == 29 and any(r[6] == "p28" for r in valid[1:])   # the jump stays in the history
    assert not (qd / "2026-12-23-stale.csv").exists()


def test_collapse_holds_whole_shop(tmp_path):
    prev = [row("s1", f"p{i}", 10, "2026-12-22") for i in range(40)]
    today = [row("s1", f"p{i}", 10) for i in range(10)]           # 10 of 40: broken read
    prices, shops = {}, {"s1": 40}
    valid, held = q.split(H, today, "2026-12-23", prices, shops)
    assert valid == [] and {r for r, _ in held} == {"collapse"}
    # a small shop (under 20 rows yesterday) is never "collapsed"
    valid, held = q.split(H, today[:2], "2026-12-23", {}, {"s1": 10})
    assert len(valid) == 2 and held == []


def test_ambiguous_yesterday_is_not_a_jump(tmp_path):
    h = tmp_path / "h"
    h.mkdir()
    write(h / "2026-12-22.csv.gz", [row("s1", "p", 10, "2026-12-22"), row("s1", "p", 30, "2026-12-22")])
    prices, _ = q.previous_prices(str(h / "2026-12-22.csv.gz"))
    valid, held = q.split(H, [row("s1", "p", 30)], "2026-12-23", prices, {})
    assert len(valid) == 1 and held == []


def test_nothing_held_leaves_file_untouched(tmp_path):
    h, qd = tmp_path / "h", tmp_path / "q"
    h.mkdir()
    write(h / "2026-12-23.csv.gz", [row("s1", "p", 10)])
    before = (h / "2026-12-23.csv.gz").read_bytes()
    q.main([str(h), str(qd), "2026-12-23"])
    assert (h / "2026-12-23.csv.gz").read_bytes() == before and not qd.exists()
