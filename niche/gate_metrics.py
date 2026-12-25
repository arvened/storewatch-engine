#!/usr/bin/env python3
"""Gate metrics for the morning summary (Eduard's gate checklist, «Все пять», 23.12.2026).

For every switched-on niche that has a quarantine file today, and for every pilot niche, one line:
valid rows in today's history, rows held in quarantine by reason, quarantine share, cost of a valid
row (requests and seconds of today's run per 1 000 valid rows) and the three shops with the most rows
held back, so a degrading shop or reader is visible the same morning.

    python niche/gate_metrics.py --registry data/niches.json --history data/history \
        --quarantine data/quarantine --usage data/usage.csv --out data/status/latest.md [--today D]

Appends a section «## Карантин» to the private summary; prints counts only. Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import json
import os
import sys
from collections import Counter

csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))
REASONS = ("stale", "zero", "collapse", "jump", "outlier")    # outlier: niche/outlier.py (tea first, 23.12.2026)
LABEL = {"stale": "старые", "zero": "цена 0", "collapse": "обвал", "jump": "скачок", "outlier": "выброс x100"}
TOP = 15            # since 25.12.2026 every niche has a quarantine: the table shows pilot niches + the worst 15


def count_rows(path):
    if not os.path.isfile(path):
        return None
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        return max(0, sum(1 for _ in csv.reader(f)) - 1)


def held(path):
    """-> (Counter by reason, Counter by shop host, rows still in the history but flagged).
    Reads <day>.csv.gz and, since 25.12.2026, <day>-stale.csv (a count per shop instead of the rows)."""
    reasons, shops, flagged = Counter(), Counter(), 0
    spath = path[:-len(".csv.gz")] + "-stale.csv" if path.endswith(".csv.gz") else ""
    if spath and os.path.isfile(spath):
        with open(spath, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                try:
                    n = int(r.get("rows") or 0)
                except ValueError:
                    continue
                reasons["stale"] += n
                shops[(r.get("store_url") or "").split("://")[-1].split("/")[0]] += n
    if not os.path.isfile(path):
        return reasons, shops, flagged
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        header = next(r, None) or []
        si = header.index("store_url") if "store_url" in header else None
        for row in r:
            if not row:
                continue
            if row[0] == "jump_flag":      # stays in the history: listed, not held back
                flagged += 1
                continue
            reasons[row[0]] += 1
            if si is not None and si < len(row):
                shops[row[si].split("://")[-1].split("/")[0]] += 1
    return reasons, shops, flagged


def usage_today(path, today):
    out = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("date") == today:
                    sec, req = out.get(r["market"], (0.0, 0))
                    try:
                        out[r["market"]] = (sec + float(r.get("seconds") or 0), req + int(float(r.get("requests") or 0)))
                    except ValueError:
                        pass
    return out


def build(registry, history, quarantine, usage, today):
    rows, total_valid, total_held, total_flag, n = [], 0, 0, 0, 0
    for e in registry.get("niches", []):
        nid = e["id"]
        if not e.get("on", True):
            continue
        qpath = os.path.join(quarantine, nid, f"{today}.csv.gz")
        spath = os.path.join(quarantine, nid, f"{today}-stale.csv")
        has_q = os.path.isfile(qpath) or os.path.isfile(spath)
        valid = count_rows(os.path.join(history, nid, f"{today}.csv.gz"))
        if valid is None:
            if e.get("pilot"):
                rows.append((2.0, f"| {nid} | нет файла за день | | | | |"))
            continue
        n += 1
        reasons, shops, flagged = held(qpath)
        if not has_q and not e.get("pilot"):
            total_valid += valid
            continue
        h = sum(reasons.values())
        total_valid += valid
        total_held += h
        total_flag += flagged
        frac = h / (valid + h) if valid + h else 0.0
        share = f"{frac * 100:.1f}%" if valid + h else "—"
        by = ", ".join(f"{LABEL[r]} {reasons[r]}" for r in REASONS if reasons.get(r)) or "—"
        if flagged:
            by += f"; скачков помечено {flagged}"
        sec, req = usage.get(nid, (0.0, 0))
        cost = f"{req / valid * 1000:.0f} запр., {sec / valid * 1000:.0f} с" if valid else "—"
        top = ", ".join(f"{s} {c}" for s, c in shops.most_common(3)) or "—"
        rank = 2.0 if e.get("pilot") else frac
        rows.append((rank, f"| {nid} | {valid} | {h} ({share}) | {by} | {cost} | {top} |"))
    if not rows:
        return [], 0, 0
    rows.sort(key=lambda r: -r[0])
    shown = rows[:TOP + sum(1 for r in rows if r[0] >= 2.0)]
    share_all = total_held / (total_valid + total_held) * 100 if total_valid + total_held else 0
    head = ["", f"## Карантин (гейты 23.12.2026) — {today}",
            "Строки, которые не пошли в историю дня, лежат в quarantine/<ниша>/ (перенесены, не удалены; "
            "старые снимки — счётчиком по магазину). Скачки ±40% остаются в истории и только помечаются.",
            f"Всего: {n} ниш, в истории {total_valid} строк, в карантине {total_held} ({share_all:.1f}%), "
            f"скачков помечено {total_flag}." + (f" Ниже — {len(shown)} ниш с наибольшей долей." if len(rows) > len(shown) else ""),
            "", "| Ниша | В истории | В карантине | Причины | На 1000 строк | Больше всего у магазинов |",
            "|---|---|---|---|---|---|"]
    return head + [r[1] for r in shown], total_valid, total_held


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", required=True)
    ap.add_argument("--history", required=True)
    ap.add_argument("--quarantine", required=True)
    ap.add_argument("--usage", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--today", default="")
    a = ap.parse_args(argv)
    today = a.today or dt.datetime.now(dt.timezone.utc).date().isoformat()
    with open(a.registry, encoding="utf-8") as f:
        registry = json.load(f)
    lines, v, h = build(registry, a.history, a.quarantine, usage_today(a.usage, today), today)
    if lines:
        with open(a.out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    print(f"gate metrics: {max(0, len(lines) - 7)} niche line(s), {h} rows in quarantine, {v} valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
