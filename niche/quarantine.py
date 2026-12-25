#!/usr/bin/env python3
"""Quarantine for one niche's day of price history (Eduard's gate checklist, «Все пять», 23.12.2026).

Runs inside niche/run.sh right after the day's export: pilot niches 24-25.12.2026, all niches (Europe and
the Americas run) since 25.12.2026; a niche with "quarantine": false in its registry is left out.

Rows that must not go into the valid history are MOVED, never deleted, from
    history/<niche>/<day>.csv.gz      (valid slice, read by everything downstream)
to  quarantine/<niche>/<day>.csv.gz   (same columns + a first column "reason")

Reasons (checked in this order, a row gets the first that fits):
  stale     the shop was not read today; the export repeated its last good snapshot (taken_at not today)
  zero      price is not a number, zero or negative
  collapse  the shop has fewer than half of its rows of the previous history day (at least 20 then):
            a broken read, not an assortment change, so the whole shop's day is held back
  jump      the price moved by 40% or more against the previous history day (same shop, page, title,
            variant and pack weight; a key listed twice with different prices yesterday is not compared).
            Since 25.12.2026 (two pilot nights: most jumps were real price changes) a jump row STAYS in the
            history and a copy is listed in the quarantine file as "jump_flag"; --jumps move restores the pilot.

Since 25.12.2026 for all niches (Eduard «Делай, как считаешь нужным»). Stale rows are written only as a
count per shop and snapshot time to quarantine/<niche>/<day>-stale.csv: they are the shop's old snapshot,
already in the history of its own day, so storing them again every day would only grow the repository.

Nothing else changes: same columns, same order of the remaining rows. Prints counts only (the caller
writes the output to the private log). Standard library only.

    python niche/quarantine.py HISTORY_DIR/<niche> QUARANTINE_DIR/<niche> DAY [--jump 0.4] [--collapse 0.5]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import os
import re
import sys
from collections import Counter

csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))
DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.csv\.gz$")


def _price(text):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return None
    return v if v == v else None          # NaN is not a price


KEY = ("store_url", "handle", "product_title", "variant_title", "weight_g")


def _key(row, cols):
    return tuple(row[cols[c]] if c in cols else "" for c in KEY)


def previous_day_file(folder, day):
    days = sorted(f for f in os.listdir(folder) if DAY_FILE.match(f) and f[:10] < day)
    return os.path.join(folder, days[-1]) if days else None


def read(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        header = next(r, None)
        return header, list(r)


def previous_prices(path):
    """-> ({key: price or None if ambiguous}, Counter rows per shop) for the fresh rows of the previous day."""
    prices, per_shop = {}, Counter()
    if not path:
        return prices, per_shop
    header, rows = read(path)
    if not header:
        return prices, per_shop
    cols = {c: i for i, c in enumerate(header)}
    day = os.path.basename(path)[:10]
    for row in rows:
        if len(row) != len(header) or row[cols["taken_at"]][:10] != day:
            continue
        per_shop[row[cols["store_url"]]] += 1
        p = _price(row[cols["price"]])
        if p and p > 0:
            k = _key(row, cols)
            # the same page and variant listed twice with different prices: no reliable "yesterday"
            prices[k] = p if prices.get(k, p) == p else None
    return prices, per_shop


def split(header, rows, day, prev_prices, prev_shops, jump=0.4, collapse=0.5, flag_jumps=False):
    """-> (valid rows, [(reason, row)]). Pure function, used by the tests.
    flag_jumps: a jump row is reported in the held list but also stays in the valid rows."""
    cols = {c: i for i, c in enumerate(header)}
    out, held = [], []
    fresh_shop = Counter(row[cols["store_url"]] for row in rows
                         if len(row) == len(header) and row[cols["taken_at"]][:10] == day)
    collapsed = {s for s, n in prev_shops.items()
                 if n >= 20 and fresh_shop.get(s, 0) and fresh_shop[s] < collapse * n}
    for row in rows:
        if len(row) != len(header):
            held.append(("zero", row + [""] * (len(header) - len(row))))   # malformed row: no usable price
            continue
        p = _price(row[cols["price"]])
        if row[cols["taken_at"]][:10] != day:
            reason = "stale"
        elif p is None or p <= 0:
            reason = "zero"
        elif row[cols["store_url"]] in collapsed:
            reason = "collapse"
        else:
            old = prev_prices.get(_key(row, cols))
            reason = "jump" if old and abs(p / old - 1) >= jump else ""
        if reason:
            held.append((reason, row))
        if not reason or (reason == "jump" and flag_jumps):
            out.append(row)
    return out, held


def write(path, header, rows):
    tmp = path + ".tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("history")
    ap.add_argument("quarantine")
    ap.add_argument("day")
    ap.add_argument("--jump", type=float, default=0.4)
    ap.add_argument("--collapse", type=float, default=0.5)
    ap.add_argument("--jumps", choices=("flag", "move"), default="flag",
                    help="flag (default, 25.12.2026): jump rows stay in the history, a copy is listed as jump_flag; "
                         "move: as in the pilot 24-25.12")
    a = ap.parse_args(argv)
    path = os.path.join(a.history, f"{a.day}.csv.gz")
    if not os.path.isfile(path):
        print("quarantine: no history file for the day - nothing to do")
        return 0
    header, rows = read(path)
    need = {"store_url", "taken_at", "handle", "variant_title", "price"}
    if not header or not need <= set(header):
        print("quarantine: unexpected columns - left as is")
        return 0
    prev_prices, prev_shops = previous_prices(previous_day_file(a.history, a.day))
    valid, held = split(header, rows, a.day, prev_prices, prev_shops, a.jump, a.collapse,
                        flag_jumps=a.jumps == "flag")
    cols = {c: i for i, c in enumerate(header)}
    moved, listed, stale = [], [], Counter()
    for reason, row in held:
        if reason == "jump" and a.jumps == "flag":
            listed.append(["jump_flag"] + row)        # pilot 24-25.12: most ±40% jumps were real price changes
        elif reason == "stale":
            # the shop's old snapshot repeated by the export: those rows are already in the history of
            # their own day, so only a count per shop and snapshot time is kept (no daily duplicates in git)
            stale[(row[cols["store_url"]], row[cols["taken_at"]])] += 1
        else:
            moved.append([reason] + row)
    if moved or listed or stale:
        os.makedirs(a.quarantine, exist_ok=True)
        if moved or listed:          # quarantine first: nothing can be lost if the run stops in between
            write(os.path.join(a.quarantine, f"{a.day}.csv.gz"), ["reason"] + header, moved + listed)
        if stale:
            with open(os.path.join(a.quarantine, f"{a.day}-stale.csv"), "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["store_url", "taken_at", "rows"])
                w.writerows([s, t, n] for (s, t), n in sorted(stale.items()))
        if moved or stale:
            write(path, header, valid)
    counts = Counter(r for r, _ in held)
    total = len(rows)
    print(f"quarantine: {len(moved) + sum(stale.values())} of {total} rows held back, {len(listed)} flagged"
          + (" (" + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + ")" if held else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
