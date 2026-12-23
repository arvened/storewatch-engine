#!/usr/bin/env python3
"""Archive control after the night run (main law of the project, Eduard 20.12.2026:
"жесткий контроль за работой монитора - как основной закон").

For every switched-on niche of the registry it checks what was really SAVED, not only collected:
  1. collected on schedule: a usage.csv row today, or within the last N days for "every": N;
  2. history: history/<niche>/<today>.csv.gz (or backfill-<today>.csv.gz) exists and is not empty;
  3. database: status/saved.csv has "<today>,<niche>,db,<today>" (written by save.sh after the push
     of a database that run.sh stamped as saved today);
  4. Cloudflare R2 (with --expect-r2): status/saved.csv has "<today>,<niche>,r2,<today>".
Checks 2-4 apply to niches collected today. Why: 17-20.12.2026 five niches were collected every day
(usage.csv was written) but nothing was saved, and the summary showed them as fine.

Appends a section "## Архив" to the summary file, prints one line per gap and writes gaps=<N>
to $GITHUB_OUTPUT. The workflow fails the run when N > 0. Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys


def load_usage(path):
    days = {}
    if path and os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.reader(f):
                if len(row) >= 2 and row[0][:4].isdigit():
                    days.setdefault(row[1], set()).add(row[0])
    return days


def load_saved(path):
    """(day, niche, kind) -> set of data days stamped on the saved databases that day.
    A set: a later backup run that skipped the niche may add a row without a stamp (21.12.2026)."""
    out = {}
    if path and os.path.exists(path):
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.reader(f):
                if len(row) >= 3:
                    out.setdefault((row[0], row[1], row[2]), set()).add(row[3] if len(row) > 3 else "")
    return out


def history_ok(folder, day):
    for name in (f"{day}.csv.gz", f"backfill-{day}.csv.gz"):
        p = os.path.join(folder, name)
        if os.path.isfile(p) and os.path.getsize(p) > 0:
            return True
    return False


def check(registry, usage, saved, history_dir, today, expect_r2=False, only=None):
    """Returns (number of niches checked, list of (niche, problem)).
    only: check just these niche codes (the automatic retry run)."""
    t = today.isoformat()
    gaps, checked = [], 0
    for e in registry.get("niches", []):
        if not e.get("on", True):
            continue
        n = e["id"]
        if only and n not in only:
            continue
        checked += 1
        every = max(1, int(e.get("every", 1) or 1))
        days = usage.get(n, set())
        if not any((today - dt.timedelta(days=k)).isoformat() in days for k in range(every)):
            gaps.append((n, "не собрана по графику" + (f" (раз в {every} дн.)" if every > 1 else "")))
            continue
        if t not in days:
            continue  # quiet niche, collected earlier within its N days
        if not history_ok(os.path.join(history_dir, n), t):
            gaps.append((n, "собрана, но в архив (history) день не записан"))
        if t not in saved.get((t, n, "db"), set()):
            gaps.append((n, "база не обновлена за сегодня"))
        if expect_r2 and t not in saved.get((t, n, "r2"), set()):
            gaps.append((n, "копия в R2 не ушла"))
    return checked, gaps


def write_gate(path, registry, only, gap_niches, today):
    """Publish gate (Eduard «Все пять», 23.12.2026): every archive check of the day is appended to one
    JSON file; niche/publish_gate.py lets the public pages update only when the last full check, corrected
    by the later partial runs (automatic retry, manual "only"), leaves no gap."""
    checked = [e["id"] for e in registry.get("niches", [])
               if e.get("on", True) and (not only or e["id"] in only)]
    entries = []
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                entries = json.load(f).get("checks", [])
        except (OSError, ValueError):
            entries = []
    entries.append({"at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
                    "kind": "partial" if only else "full", "checked": checked, "gaps": sorted(gap_niches),
                    "run": os.environ.get("GITHUB_RUN_ID", "")})
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"day": today.isoformat(), "checks": entries}, f, ensure_ascii=False, indent=1)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", required=True)
    ap.add_argument("--usage", required=True)
    ap.add_argument("--saved", required=True)
    ap.add_argument("--history", required=True)
    ap.add_argument("--out", required=True, help="summary file; a section is appended")
    ap.add_argument("--today", default="")
    ap.add_argument("--expect-r2", action="store_true")
    ap.add_argument("--telegram", action="store_true", help="send a Telegram message when there are gaps")
    ap.add_argument("--only", default="", help="space separated niche codes (retry run)")
    ap.add_argument("--retry-note", default="", help="line added to the section, e.g. that a retry was started")
    ap.add_argument("--list-file", default="", help="write the gap niche codes here (never to the public log)")
    ap.add_argument("--gate-file", default="", help="append this check to status/gate/<day>.json (publish gate)")
    a = ap.parse_args(argv)
    with open(a.registry, encoding="utf-8") as f:
        registry = json.load(f)
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(dt.timezone.utc).date()
    only = set(a.only.split()) or None
    checked, gaps = check(registry, load_usage(a.usage), load_saved(a.saved), a.history, today, a.expect_r2, only)
    niches = sorted({n for n, _ in gaps})
    lines = ["", "## Архив (основной закон: каждый день проверяем, что сохранено)"]
    if gaps:
        lines.append(f"🔴 Пропуски: {len(niches)} ниш из {checked}.")
        lines += [f"- {n}: {p}" for n, p in gaps]
        if a.retry_note:
            lines.append(a.retry_note)
    else:
        lines.append(f"✅ Все {checked} ниш: день в архиве, база и копия на месте.")
    with open(a.out, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"archive: {checked} niches checked, {len(niches)} with gaps")
    # the public log shows counts only (niche codes stay in the private summary, as in run.sh)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"gaps={len(niches)}\n")
    if a.list_file:
        with open(a.list_file, "w", encoding="utf-8") as f:
            f.write(" ".join(niches))
    if a.gate_file:
        write_gate(a.gate_file, registry, only, niches, today)
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    if a.telegram and tok and chat and gaps:
        text = f"АРХИВ {today:%d.%m}: пропуски в {len(niches)} нишах: " + ", ".join(niches)
        try:
            sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
            from storewatch.notify import send_telegram
            send_telegram(tok, chat, text)
        except Exception as exc:
            print(f"telegram skipped: {type(exc).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
