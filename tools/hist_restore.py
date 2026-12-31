#!/usr/bin/env python3
"""Rebuild price history days from Cloudflare R2 alone (switch 31.12.2026: R2 is the main copy).

R2 keeps each niche as hist/<niche>/base/<day>.csv.gz (full copy) and hist/<niche>/delta/<day>.csv.gz
(changes since the previous stored day), see niche/history_r2.py. This tool walks the chain and
writes ordinary day files history/<niche>/<day>.csv.gz again: same rows as the original day
(row order is not kept), so everything that reads history/ can work from the restored folder.
It only reads R2 and writes to --out; it never writes to R2 or to git.

    python tools/hist_restore.py --niche choco --out restored/            # every stored day
    python tools/hist_restore.py --niche choco --day 2026-12-30 --out restored/
    python tools/hist_restore.py --niche cosmetics-us --prefix us/ --out restored/
    python tools/hist_restore.py --niche choco --list                     # stored days only

Needs R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY (via niche/r2.sh).
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "niche"))
import history_delta as hd  # noqa: E402
import history_r2 as hr  # noqa: E402


def restore(niche, out, day=None, since=None):
    """-> list of written day files. day: only that day; since: that day and later."""
    have = hr.stored(niche)
    if not have:
        raise SystemExit(f"{niche}: nothing in R2 under {hr.PREFIX}hist/{niche}/")
    days = sorted(have)
    if day and day not in have:
        raise SystemExit(f"{niche}: {day} is not stored in R2")
    last = day or days[-1]
    first = day or since or days[0]
    chain = [d for d in days if d <= last]
    bases = [i for i, d in enumerate(chain) if have[d][0] == "base" and d <= first]
    if not bases:
        raise SystemExit(f"{niche}: no full copy at or before {first}")
    os.makedirs(os.path.join(out, niche), exist_ok=True)
    written = []
    header = rows = times = None
    with tempfile.TemporaryDirectory() as tmp:
        for d in chain[bases[-1]:]:
            local = os.path.join(tmp, f"{d}.csv.gz")
            hr.r2("get", f"{hr.PREFIX}hist/{niche}/{have[d][0]}/{d}.csv.gz", local)
            if have[d][0] == "base":
                header, rows, times = hd.read(local)
            else:
                rows, times = hd.apply(header, rows, local)
            os.remove(local)
            if d >= first:
                path = os.path.join(out, niche, f"{d}.csv.gz")
                hd.write_rows(path, header, rows, times)
                written.append(path)
    return written


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--niche", required=True)
    ap.add_argument("--out", default="restored")
    ap.add_argument("--day", default="", help="one day YYYY-MM-DD (default: every stored day)")
    ap.add_argument("--since", default="", help="this day and later")
    ap.add_argument("--prefix", default="", help='R2 folder of a region, e.g. "us/"')
    ap.add_argument("--list", action="store_true", help="only list the stored days")
    a = ap.parse_args(argv)
    hr.PREFIX = a.prefix
    if a.list:
        for d, (kind, size) in sorted(hr.stored(a.niche).items()):
            print(d, kind, size)
        return 0
    files = restore(a.niche, a.out, a.day or None, a.since or None)
    print(f"{a.niche}: {len(files)} day(s) rebuilt from R2 into {os.path.join(a.out, a.niche)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
