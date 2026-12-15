"""Shrink one niche database: keep only the niche's own stores (stores.market == niche id).

Decision 15.12.2026 (Eduard: "Контролируй, пока платить не можем"): R2 copies must stay well under the free 10 GB.
Most niche databases still carry ~89 MB of the shared starter database (other niches' stores).
Safety: if the niche has no own stores, or the own rows change, the file is left as it was (exit 2).

usage: python r2_slim.py IN.db NICHE_ID
"""
import sqlite3, sys

db, niche = sys.argv[1], sys.argv[2]
c = sqlite3.connect(db)
own = c.execute("select count(*) from stores where market=?", (niche,)).fetchone()[0]
if own == 0:
    print(f"{niche}: no own stores (market={niche}) - left unchanged"); sys.exit(2)
q_own = """select count(*) from variants v join snapshots s on s.id=v.snapshot_id
           join stores t on t.url=s.store_url where t.market=?"""
before = c.execute(q_own, (niche,)).fetchone()[0]
c.execute("create temp table keep as select url from stores where market=?", (niche,))
c.execute("delete from variants where snapshot_id in (select id from snapshots where store_url not in (select url from keep))")
c.execute("delete from snapshots where store_url not in (select url from keep)")
for t in ("page_memory", "gtin_cache"):
    c.execute(f"delete from {t} where store_url not in (select url from keep)")
c.execute("delete from stores where url not in (select url from keep)")
after = c.execute(q_own, (niche,)).fetchone()[0]
if after != before:
    c.rollback(); print(f"{niche}: own rows changed {before}->{after} - left unchanged"); sys.exit(2)
c.commit(); c.execute("vacuum"); c.close()
print(f"{niche}: kept {own} stores, {after} own price rows")
