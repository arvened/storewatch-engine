#!/usr/bin/env python3
"""One morning summary for ALL niches: which were collected, how many stores, how long.

Reads the niche registry (niches.json in the private data repo) and usage.csv files
(niche data repo + optionally the coffee data repo) and writes one Markdown table:

    python niche/status.py --registry data/niches.json --usage data/usage.csv \
        [--coffee-usage coffee/usage.csv] --out data/status/latest.md [--days 7] [--telegram]

Output stays in the private repository. With --telegram and TELEGRAM_BOT_TOKEN /
TELEGRAM_CHAT_ID set, a short text (counts only, no store names) goes to Telegram.
Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
from collections import defaultdict


def load_usage(paths):
    rows = defaultdict(dict)  # market -> day -> (seconds, requests, stores)
    for p in paths:
        if not p or not os.path.exists(p):
            continue
        with open(p, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                try:
                    m, d = r["market"].strip(), r["date"].strip()
                    sec = float(r.get("seconds") or 0)
                    req = int(float(r.get("requests") or 0))
                    st = int(float(r.get("stores") or 0))
                except (KeyError, ValueError):
                    continue
                old = rows[m].get(d)
                if old is None or sec > old[0]:  # several runs a day: keep the biggest
                    rows[m][d] = (sec, req, st)
    return rows


def build(registry, usage, days, today, coffee=None, coffee_active=None):
    dates = [today - dt.timedelta(days=i) for i in range(days - 1, -1, -1)]
    head = "| Ниша | Код | " + " | ".join(d.strftime("%d.%m") for d in dates) + " | Магазинов | Запросов | Мин |"
    sep = "|" + "---|" * (len(dates) + 5)
    lines = [f"# МОНИТОР — сводка сбора на {today:%d.%m.%Y}", "",
             "✅ собрано, — нет записи. Последние цифры — за последний день со сбором.", "", head, sep]
    ok_today, missing = 0, []
    entries = [e for e in registry.get("niches", []) if e.get("on", True)]
    coffee = coffee or {}
    extra = sorted(m for m in coffee if re.fullmatch(r"[a-z0-9_-]+", m) and m != "market")
    if coffee_active is not None:  # markets switched off (markets-off/) are not reported as missing
        extra = [m for m in extra if m in coffee_active]
    for e in entries + [{"id": m, "niche": "coffee", "_coffee": True} for m in extra]:
        m = e["id"]
        days_m = (coffee if e.get("_coffee") else usage).get(m, {})
        marks = ["✅" if d.isoformat() in days_m else "—" for d in dates]
        last = max(days_m) if days_m else None
        sec, req, st = days_m[last] if last else (0, 0, 0)
        lines.append(f"| {e.get('niche', '')} | {m} | " + " | ".join(marks) +
                     f" | {st} | {req} | {round(sec / 60)} |")
        # a niche collected once in N days ("every": N, decision 20.12.2026) is fresh for N days
        every = max(1, int(e.get("every", 1) or 1))
        if any((today - dt.timedelta(days=k)).isoformat() in days_m for k in range(every + 1)):
            ok_today += 1
        else:
            missing.append(m)
    total = len(entries) + len(extra)
    lines += ["", f"За последние сутки собрано: **{ok_today} из {total}**."]
    if missing:
        lines.append("Нет свежих данных: " + ", ".join(missing))
    return "\n".join(lines) + "\n", ok_today, total, missing


def active_markets(folder):
    if not folder or not os.path.isdir(folder):
        return None  # folder unknown: keep the old behaviour, report every market
    return {f[:-4] for f in os.listdir(folder) if f.endswith(".txt")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", required=True)
    ap.add_argument("--usage", action="append", default=[])
    ap.add_argument("--coffee-usage", default="")
    ap.add_argument("--coffee-markets", default="",
                    help="folder with the active coffee market lists (markets/*.txt); others are skipped")
    ap.add_argument("--out", required=True)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--today", default="")
    ap.add_argument("--telegram", action="store_true")
    a = ap.parse_args(argv)
    with open(a.registry, encoding="utf-8") as f:
        registry = json.load(f)
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(dt.timezone.utc).date()
    md, ok, total, missing = build(registry, load_usage(a.usage), a.days, today,
                                  load_usage([a.coffee_usage]) if a.coffee_usage else None,
                                  active_markets(a.coffee_markets))
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"status: {ok} of {total} niches fresh")
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    if a.telegram and tok and chat:
        text = f"МОНИТОР {today:%d.%m}: собрано {ok} из {total}."
        if missing:
            text += "\nНет свежих данных: " + ", ".join(missing)
        try:
            sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
            from storewatch.notify import send_telegram
            send_telegram(tok, chat, text)
        except Exception as exc:  # summary file is the main output; Telegram is a bonus
            print(f"telegram skipped: {type(exc).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
