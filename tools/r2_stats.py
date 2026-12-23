#!/usr/bin/env python3
"""Read-only R2 <-> git check of one history day with plain numbers (Eduard, 23.12.2026, task 1:
«подтвердить фактические строки, уникальные магазины и суммы по choco и tea за 23.12»).

For each niche the day is rebuilt from R2 alone (last full copy + daily changes, the same way
niche/history_r2.py checks it) and compared with the git file history/<niche>/<day>.csv.gz:
rows, unique shops, sum of prices, rows with price 0, and whether the rows are identical.

Only `ls` and `get` go to R2: nothing is stored, changed or deleted there or in git.

    python tools/r2_stats.py --history data/history --niches "tea choco" --day 2026-12-23 --out OUT.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import tempfile
from decimal import Decimal, InvalidOperation

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "niche"))
import history_delta as hd  # noqa: E402
import history_r2 as hr  # noqa: E402

READ_ONLY = {"ls", "get"}


def r2_read(*args):
    if args[0] not in READ_ONLY:
        raise RuntimeError(f"r2 {args[0]} is not allowed here (read-only)")
    return hr.r2(*args)


def stats(header, rows):
    """header with taken_at; rows = Counter of tuples without taken_at"""
    cols = [c for c in header if c != "taken_at"]
    si, pi = cols.index("store_url"), cols.index("price")
    n = zero = bad = 0
    total = Decimal(0)  # exact: float sums depend on row order (tea has one price of 2.079e16)
    shops = set()
    for row, k in rows.items():
        n += k
        shops.add(row[si])
        try:
            p = Decimal(row[pi])
        except InvalidOperation:
            bad += k
            continue
        total += p * k
        if p == 0:
            zero += k
    return dict(rows=n, unique_shops=len(shops), price_sum=float(round(total, 2)), zero_price_rows=zero,
                bad_price_rows=bad)


def pct(a, b):
    if a is None or b is None:
        return None
    if b == 0:
        return 0.0 if a == 0 else None
    return round(100.0 * (a - b) / b, 4)


def check(niche, folder, day, tmp):
    src = os.path.join(folder, f"{day}.csv.gz")
    out = dict(niche=niche, day=day)
    if os.path.exists(src):
        gh, grows, gtimes = hd.read(src)
        out["git"] = stats(gh, grows)
    else:
        gh = grows = gtimes = None
        out["git"] = None
    have = hr.stored(niche)
    if day not in have:
        out["r2"] = None
        out["note"] = "day not in R2"
        return out
    man = hr.load_manifest(niche, tmp).get("days", {})
    chain = [d for d in sorted(have) if d <= day]
    start = max(i for i, d in enumerate(chain) if have[d][0] == "base")
    header = rows = times = None
    sums_ok = True
    for d in chain[start:]:
        kind = have[d][0]
        local = os.path.join(tmp, f"{niche}-{d}.r2.csv.gz")
        r2_read("get", f"hist/{niche}/{kind}/{d}.csv.gz", local)
        if man.get(d, {}).get("sha256") not in (None, hr.content_sha(local)):
            sums_ok = False
        if kind == "base":
            header, rows, times = hd.read(local)
        else:
            rows, times = hd.apply(header, rows, local)
        os.remove(local)
    out["r2"] = stats(header, rows)
    out["r2_chain"] = dict(base=chain[start], days=len(chain) - start, manifest_sums_ok=sums_ok)
    if out["git"]:
        out["identical_rows"] = (header, rows, times) == (gh, grows, gtimes)
        out["diff_abs"] = {k: (int(out["r2"][k] - out["git"][k]) if k != "price_sum"
                               else float(Decimal(str(out["r2"][k])) - Decimal(str(out["git"][k]))))
                           for k in ("rows", "unique_shops", "price_sum")}
        out["diff_pct"] = {k: pct(out["r2"][k], out["git"][k]) for k in ("rows", "unique_shops", "price_sum")}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--history", required=True)
    ap.add_argument("--niches", required=True)
    ap.add_argument("--day", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = []
    with tempfile.TemporaryDirectory() as tmp:
        for n in a.niches.split():
            try:
                res.append(check(n, os.path.join(a.history, n), a.day, tmp))
            except Exception as exc:  # one niche must not hide the other
                res.append(dict(niche=n, day=a.day, error=f"{type(exc).__name__}: {str(exc)[:200]}"))
    ok = all(r.get("identical_rows") is True for r in res)
    doc = dict(checked_at=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
               day=a.day, status="ok" if ok else ("unknown" if any("error" in r or not r.get("r2") or not r.get("git") for r in res) else "mismatch"),
               niches=res)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(doc["status"])  # the public log shows only ok / mismatch / unknown
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
