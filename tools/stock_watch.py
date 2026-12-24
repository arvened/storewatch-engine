"""Empty shelves for ONE brand - INTERNAL draft (Eduard, 24.12.2026): not in any email, page or price list.

Usage: python3 tools/stock_watch.py OUT_DIR "Brand" db:market [db:market ...]
Writes OUT_DIR/empty-shelves.csv, prints a one-line JSON summary (counts only).

Counted: out of stock on the shop's last two reading days AND in stock at an earlier reading in the last 14 days.
Left out: shops that never show "out of stock" (nothing can be said about them) and shops with 80%+ of all their
products out (closed or a reading fault).
"""
import csv, json, os, sqlite3, sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brandmatch as B
import brand_report as R
import price_alerts as A

DAYS, MAX_OUT = 14, 0.8


def shelf(days):
    """days: [(day, in_stock or None when absent)] oldest first -> 'empty' | 'out' | 'in' | 'gone'."""
    known = [x for x in days if x[1] is not None]
    if not days or days[-1][1] is None:
        return "gone"
    if days[-1][1]:
        return "in"
    if len(days) >= 2 and days[-2][1] is False and any(v for _, v in known):
        return "empty"
    return "out"


def watch(pairs, brand):
    rows = []
    sums = {"shops": 0, "shops_never_out": 0, "shops_mostly_out": 0, "offers": 0, "out": 0, "empty": 0}
    for pair in pairs:
        db, market = pair.rsplit(":", 1)
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        for url, platform, sid, day in A.latest(con, market):
            lo = (date.fromisoformat(day) - timedelta(days=DAYS)).isoformat()
            snaps = {}
            for s, at in con.execute("select id, taken_at from snapshots where store_url=? and status='ok' and taken_at>=? "
                                     "order by taken_at", (url, lo)):
                snaps[at[:10]] = s                            # the last good reading of each day
            last = {v[0]: v for v in A.variants(con, sid, brand)}
            if not last:
                continue
            sums["shops"] += 1
            total, out = con.execute("select count(*), sum(available=0) from variants where snapshot_id=?", (sid,)).fetchone()
            if not out:
                sums["shops_never_out"] += 1
                continue
            if out / total >= MAX_OUT:
                sums["shops_mostly_out"] += 1
                continue
            seen = {d: {v[0]: v[5] for v in A.variants(con, s, brand)} for d, s in snaps.items()}
            for vid, (_, full, handle, price, _, _, gtin) in last.items():
                s, n, tk = B.parse(full, B.norm_brand(brand))
                if R.kind((B.norm_brand(brand), url, "", gtin, s, n, tk, price, 0, full)) != "regular":
                    continue
                days = [(d, seen[d].get(vid)) for d in sorted(seen)]
                state = shelf(days)
                sums["offers"] += 1
                sums["out"] += state in ("out", "empty")
                if state == "empty":
                    sums["empty"] += 1
                    rows.append({"shop": R.shop(url), "country": B.country(url, market), "product": full[:120],
                                 "last_in_stock": max(d for d, v in days if v), "read": day,
                                 "link": A.link(url, platform, handle)})
        con.close()
    rows.sort(key=lambda r: (r["shop"], r["product"]))
    return rows, sums


def main(argv):
    rows, sums = watch(argv[2:], argv[1])
    os.makedirs(argv[0], exist_ok=True)
    with open(os.path.join(argv[0], "empty-shelves.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["shop", "country", "product", "last_in_stock", "read", "link"])
        w.writeheader()
        w.writerows(rows)
    print(json.dumps(sums))


if __name__ == "__main__":
    main(sys.argv[1:])
