"""Before cleaning the git databases (planned ~29.12.2026, only on Eduard's word): check that every
"foreign" store kept inside another niche's database is fully present in its own niche's database.

usage: dup_check.py scan DB NICHE OUT.json   (one database -> per-store set of snapshot times)
       dup_check.py report DIR               (compare all scans; prints unique rows that would be lost)
"""
import glob, json, os, sqlite3, sys

if sys.argv[1] == "scan":
    db, niche, out = sys.argv[2:5]
    c = sqlite3.connect(db)
    res = {}
    for url, market in c.execute("select url, coalesce(market,'') from stores"):
        rows = c.execute("""select s.taken_at, count(v.snapshot_id) from snapshots s
                            left join variants v on v.snapshot_id=s.id
                            where s.store_url=? group by s.id""", (url,)).fetchall()
        res[url] = {"market": market, "snaps": {t: n for t, n in rows}}
    json.dump({"niche": niche, "stores": res}, open(out, "w"))
else:
    scans = [json.load(open(f)) for f in glob.glob(os.path.join(sys.argv[2], "*.json"))]
    own = {}
    for s in scans:
        for url, d in s["stores"].items():
            if d["market"] == s["niche"]:
                own[url] = d["snaps"]
    lost_snaps = lost_rows = stores_bad = 0
    lines = []
    for s in scans:
        for url, d in s["stores"].items():
            if d["market"] == s["niche"]:
                continue
            mine = own.get(url, {})
            miss = {t: n for t, n in d["snaps"].items() if n and mine.get(t, -1) < n}
            if miss:
                stores_bad += 1; lost_snaps += len(miss); lost_rows += sum(miss.values())
                lines.append(f"{s['niche']}\t{url}\t{d['market'] or '-'}\t{len(miss)} snapshots\t{sum(miss.values())} rows")
    print(f"databases scanned: {len(scans)}")
    print(f"foreign stores with data NOT in their own niche database: {stores_bad}; snapshots {lost_snaps}; price rows {lost_rows}")
    for l in sorted(lines)[:200]:
        print(l)
