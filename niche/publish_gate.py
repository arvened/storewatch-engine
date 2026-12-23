#!/usr/bin/env python3
"""Publish gate for the public pages (Eduard's gate checklist, «Все пять», 23.12.2026).

The public pages (pet food, beauty, brand lookup) may be rebuilt only when today's data passed the gates:
  1. archive control: the night run's full check is in status/gate/<today>.json and, after the later
     partial runs (automatic retry, manual "only"), no niche is left with a gap;
  2. R2 check: if status/history-r2.md was written today, it must say «ВСЁ СОВПАЛО»
     (not run yet today = not a reason to wait; the check runs after the collection).
Otherwise the pages stay as they were yesterday.

    python niche/publish_gate.py --status data/status [--today YYYY-MM-DD]

Prints one line (counts only, no niche codes: the log is public) and writes ok=true|false and
reason=... to $GITHUB_OUTPUT. Exit code is always 0: a closed gate is not an error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys


def archive_gaps(gate):
    """-> set of niches still with a gap, or None if there was no full check."""
    checks = gate.get("checks", [])
    full = [i for i, c in enumerate(checks) if c.get("kind") == "full"]
    if not full:
        return None
    last = full[-1]
    gaps = set(checks[last].get("gaps", []))
    for c in checks[last + 1:]:
        for n in c.get("checked", []):
            if n in c.get("gaps", []):
                gaps.add(n)
            else:
                gaps.discard(n)
    return gaps


def r2_state(path, today):
    """-> 'clean', 'mismatch' or 'not today'."""
    if not os.path.exists(path):
        return "not today"
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"проверка (\d{4}-\d{2}-\d{2})", text.splitlines()[0] if text else "")
    if not m or m.group(1) != today:
        return "not today"
    return "clean" if "ВСЁ СОВПАЛО" in text else "mismatch"


def decide(status_dir, today):
    path = os.path.join(status_dir, "gate", f"{today}.json")
    if not os.path.exists(path):
        return False, "archive control has not run today"
    with open(path, encoding="utf-8") as f:
        gaps = archive_gaps(json.load(f))
    if gaps is None:
        return False, "no full archive check today"
    if gaps:
        return False, f"archive gaps in {len(gaps)} niche(s)"
    r2 = r2_state(os.path.join(status_dir, "history-r2.md"), today)
    if r2 == "mismatch":
        return False, "R2 check today found mismatches"
    return True, "archive clean" + (", R2 clean" if r2 == "clean" else ", R2 check not run yet today")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", required=True)
    ap.add_argument("--today", default="")
    a = ap.parse_args(argv)
    today = a.today or dt.datetime.now(dt.timezone.utc).date().isoformat()
    ok, reason = decide(a.status, today)
    print(f"publish gate {today}: {'OPEN' if ok else 'CLOSED'} - {reason}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"ok={'true' if ok else 'false'}\nreason={reason}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
