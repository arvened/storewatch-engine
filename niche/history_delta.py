#!/usr/bin/env python3
"""Price history as changes only (decision 21.12.2026, Eduard: «Делай и четвёртое»).

A niche's daily history file (history/<niche>/<day>.csv.gz, one row per product variant)
is stored in Cloudflare R2 as:
  - a full copy ("base") on the first stored day of each month, and after any gap;
  - for every other day, only what changed since the previous stored day ("delta").

Most rows repeat yesterday's row word for word, so a delta is 1-5% of a full day.
Rows are compared as whole rows (no product key is needed) without the snapshot time,
which differs every day; each shop's snapshot time is kept in the delta separately.

Delta file (CSV, gzip): first column "op":
  T  store_url, taken_at        - snapshot time of one shop that day
  -  <row without taken_at>      - row that was there the previous day and is gone
  +  <row without taken_at>      - row that is new or changed
Applying the deltas to the base gives back every day exactly (same rows; row order
is not kept). `verify` proves it on the real files before anything relies on R2.

    python niche/history_delta.py make PREV.csv.gz TODAY.csv.gz OUT.delta.csv.gz
    python niche/history_delta.py rebuild BASE.csv.gz [DELTA ...] OUT.csv.gz
    python niche/history_delta.py same A.csv.gz B.csv.gz        (exit 0 = same rows)

Standard library only.
"""
from __future__ import annotations

import csv
import gzip
import io
import os
import sys
from collections import Counter

csv.field_size_limit(10 ** 9)


class SameShopTwice(Exception):
    """A day where one shop has two snapshot times: store it as a full copy."""


class ColumnsChanged(Exception):
    """The columns differ from the previous day: store a full copy."""


_CACHE = {}


def read(path):
    """-> header, Counter of rows without taken_at, {store_url: taken_at}.
    The last two files read are kept, so a day is not parsed twice in a row (big niches)."""
    st = os.stat(path)
    key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
    if key in _CACHE:
        h, rows, times = _CACHE[key]
        return h, Counter(rows), dict(times)
    res = _read(path)
    if len(_CACHE) >= 2:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = res
    h, rows, times = res
    return h, Counter(rows), dict(times)


def _read(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        header = next(r)
        ti, si = header.index("taken_at"), header.index("store_url")
        rows, times = Counter(), {}
        for row in r:
            if times.get(row[si], row[ti]) != row[ti]:
                raise SameShopTwice(f"{path}: shop has two snapshot times in one day")
            times[row[si]] = row[ti]
            rows[tuple(row[:ti] + row[ti + 1:])] += 1
    return header, rows, times


def write_rows(path, header, rows, times):
    ti, si = header.index("taken_at"), header.index("store_url")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for row in sorted(rows.elements()):
        row = list(row)
        w.writerow(row[:ti] + [times.get(row[si], "")] + row[ti:])
    with gzip.open(path, "wb", compresslevel=9) as f:
        f.write(buf.getvalue().encode("utf-8"))


def make(prev_path, today_path, out_path):
    h0, rows0, _ = read(prev_path)
    h1, rows1, times1 = read(today_path)
    if h0 != h1:
        raise ColumnsChanged(f"columns changed: {h0} -> {h1}")
    gone, new = rows0 - rows1, rows1 - rows0
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["op"] + h1)
    for s, t in sorted(times1.items()):
        w.writerow(["T", s, t])
    for row in sorted(gone.elements()):
        w.writerow(["-", *row])
    for row in sorted(new.elements()):
        w.writerow(["+", *row])
    with gzip.open(out_path, "wb", compresslevel=9) as f:
        f.write(buf.getvalue().encode("utf-8"))
    return sum(gone.values()), sum(new.values()), sum(rows1.values())


def apply(header, rows, delta_path):
    with gzip.open(delta_path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        dh = next(r)
        if dh[1:] != header:
            raise ColumnsChanged(f"delta columns differ from base: {delta_path}")
        times, gone, new = {}, Counter(), Counter()
        for row in r:
            op = row[0]
            if op == "T":
                times[row[1]] = row[2]
            elif op == "-":
                gone[tuple(row[1:])] += 1
            elif op == "+":
                new[tuple(row[1:])] += 1
    missing = gone - rows
    if missing:
        raise SystemExit(f"{delta_path}: {sum(missing.values())} removed rows were not there")
    return (rows - gone) + new, times


def rebuild(base_path, delta_paths, out_path=None):
    header, rows, times = read(base_path)
    for d in delta_paths:
        rows, times = apply(header, rows, d)
    if out_path:
        write_rows(out_path, header, rows, times)
    return header, rows, times


def raw(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        return next(r), Counter(tuple(row) for row in r)


def same(a_path, b_path):
    """Exactly the same rows, snapshot times included (row order aside)."""
    return raw(a_path) == raw(b_path)


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    if not a:
        raise SystemExit(__doc__)
    cmd = a.pop(0)
    if cmd == "make" and len(a) == 3:
        g, n, total = make(*a)
        print(f"delta: -{g} +{n} of {total} rows")
    elif cmd == "rebuild" and len(a) >= 2:
        rebuild(a[0], a[1:-1], a[-1])
    elif cmd == "same" and len(a) == 2:
        ok = same(*a)
        print("same" if ok else "DIFFERENT")
        raise SystemExit(0 if ok else 1)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
