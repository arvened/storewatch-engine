"""Keep only the newest snapshots in a niche database copy for R2 (decision 23.12.2026).

Eduard: «Да, делай» — the R2 copy of the working database keeps only the last day (plus the
one before it: two snapshots per shop are the least the collector needs to compare prices).
The full price history already sits in R2 as daily changes (hist/<niche>/, checked every
night), and the working database in git is not touched, so weekly reports keep their week.

usage: python tools/r2_keep.py COPY.db [KEEP=2]
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from storewatch.storage import Storage  # noqa: E402

db, keep = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 2
s = Storage(db)
before = s.db.execute("select count(*) from snapshots").fetchone()[0]
gone = s.prune(keep)
s.db.close()
print(f"r2 copy: kept the newest {keep} snapshots per shop, removed {gone} of {before}")
