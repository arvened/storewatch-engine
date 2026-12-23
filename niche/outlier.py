#!/usr/bin/env python3
"""Price outlier bound for one niche's day of history (Eduard, 23.12.2026: «Применить оба в ветке»).

Tea 20.12 and 23.12: one shop lists a spice box at 2.079e16 (its old price is 21.0). The ±40% jump
rule of the gate checklist misses it after the first day, because the wrong price repeats daily.
This bound holds back a row when its price is at least X times
  - its own old price (compare_at_price), or
  - its price on the previous history day (same shop, page, title, variant and pack weight).

Opt-in per niche: "outlier": X in the registry (niches.json) -> OUTLIER_X, used by niche/run.sh.
First on tea (rule 21.12.2026: a new feature starts on 1-2 niches).

Rows are MOVED, never deleted, from history/<niche>/<day>.csv.gz to quarantine/<niche>/<day>.csv.gz
(same columns + first column "reason" = outlier). If the quarantine file of the day already exists
(the gate quarantine), the rows are added to it. Prints counts only. Standard library only.

    python niche/outlier.py HISTORY_DIR/<niche> QUARANTINE_DIR/<niche> DAY [--x 100]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import os
import re
import sys

csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))
DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.csv\.gz$")
KEY = ("store_url", "handle", "product_title", "variant_title", "weight_g")


def _price(text):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return None
    return v if v == v and v > 0 else None      # NaN, zero and negative are not prices here


def _key(row, cols):
    return tuple(row[cols[c]] if c in cols else "" for c in KEY)


def read(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        header = next(r, None)
        return header, list(r)


def write(path, header, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    os.replace(tmp, path)


def previous_day_file(folder, day):
    days = sorted(f for f in os.listdir(folder) if DAY_FILE.match(f) and f[:10] < day)
    return os.path.join(folder, days[-1]) if days else None


def previous_prices(path):
    """-> {key: price}, or None for a key listed twice with different prices (no reliable yesterday)"""
    out = {}
    if not path:
        return out
    header, rows = read(path)
    if not header or "price" not in header:
        return out
    cols = {c: i for i, c in enumerate(header)}
    for row in rows:
        if len(row) != len(header):
            continue
        p = _price(row[cols["price"]])
        if p:
            k = _key(row, cols)
            out[k] = p if out.get(k, p) == p else None
    return out


def split(header, rows, prev, x=100.0):
    """-> (kept rows, held rows). Pure function, used by the tests."""
    cols = {c: i for i, c in enumerate(header)}
    ci = cols.get("compare_at_price")
    kept, held = [], []
    for row in rows:
        p = _price(row[cols["price"]]) if len(row) == len(header) else None
        if p is None:
            kept.append(row)             # zero / broken prices are the gate quarantine's job, not this bound's
            continue
        old = _price(row[ci]) if ci is not None else None
        before = prev.get(_key(row, cols))
        (held if (old and p >= x * old) or (before and p >= x * before) else kept).append(row)
    return kept, held


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("history")
    ap.add_argument("quarantine")
    ap.add_argument("day")
    ap.add_argument("--x", type=float, default=100.0)
    a = ap.parse_args(argv)
    if a.x <= 1:
        print("outlier: bound must be above 1 - nothing done")
        return 0
    path = os.path.join(a.history, f"{a.day}.csv.gz")
    if not os.path.isfile(path):
        print("outlier: no history file for the day - nothing to do")
        return 0
    header, rows = read(path)
    if not header or not {"store_url", "price"} <= set(header):
        print("outlier: unexpected columns - left as is")
        return 0
    kept, held = split(header, rows, previous_prices(previous_day_file(a.history, a.day)), a.x)
    if held:
        os.makedirs(a.quarantine, exist_ok=True)
        qpath = os.path.join(a.quarantine, f"{a.day}.csv.gz")
        qhead, qrows = ["reason"] + header, []
        if os.path.isfile(qpath):
            old_head, qrows = read(qpath)
            if old_head != qhead:
                print("outlier: quarantine file has other columns - left as is")
                return 0
        write(qpath, qhead, qrows + [["outlier"] + r for r in held])   # quarantine first: nothing can be lost
        write(path, header, kept)
    print(f"outlier: {len(held)} of {len(rows)} rows held back (price >= {a.x:g}x old or previous price)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
