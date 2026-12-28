#!/usr/bin/env python3
"""Signal "noticeably fewer shops than usual" (Eduard «Да, готовь и внедряй», 28.12.2026).

Why: on 28.12.2026 cosmetics-pl was read for 32 shops instead of 62 and the archive control stayed
green, because it only looks whether the day's files exist. This check counts shops.

Source: reports/<niche>/<day>.md, written by every run ("Магазинов: N" and one line per unread shop).
A niche collected today gives a signal when
  * shops read today <= 80% of the median of its last 5 collected days, and at least 3 fewer; or
  * at least 3 shops and at least 5% of the list were not started because the run's time was over.
It only informs: the archive check, the publish gate and the retry do not depend on it.

Appends a section "## Магазины" to the summary and, with --telegram, sends one message per niche and
day (the marker file remembers what was sent). The public log shows counts only. Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import statistics
import sys

DROP = 0.80          # read today <= DROP x usual
MIN_LOST = 3         # and at least so many shops fewer
LIMIT_SHARE = 0.05   # share of the list left out by the time limit
PAST_DAYS = 5
UNREAD = "⚠️ Не удалось прочитать магазин:"
TIME_OVER = UNREAD + " пропущен: лимит времени"
DAY_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")


def read_counts(path):
    """(shops in the list, shops read, shops not started for lack of time) or None if not a niche report."""
    total, unread, late = None, 0, 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            if total is None:
                m = re.match(r"Магазинов: (\d+)", line)
                if m:
                    total = int(m[1])
            elif line.startswith(UNREAD):
                unread += 1
                late += line.startswith(TIME_OVER)
    return None if total is None else (total, total - unread, late)


def check(registry, reports, today, only=None):
    """Returns (number of niches looked at, list of (niche, text))."""
    t, looked, out = today.isoformat(), 0, []
    for e in registry.get("niches", []):
        n = e["id"]
        if not e.get("on", True) or (only and n not in only):
            continue
        folder = os.path.join(reports, n)
        days = sorted(m[1] for m in map(DAY_FILE.match, os.listdir(folder)) if m) if os.path.isdir(folder) else []
        now = read_counts(os.path.join(folder, t + ".md")) if t in days else None
        if now is None:
            continue
        looked += 1
        total, read, late = now
        past = [c[1] for d in [d for d in days if d < t][-PAST_DAYS:]
                if (c := read_counts(os.path.join(folder, d + ".md")))]
        usual = statistics.median(past) if len(past) >= 2 else None
        why = []
        if usual is not None and read <= DROP * usual and usual - read >= MIN_LOST:
            why.append(f"прочитано магазинов {read}, обычно около {usual:.0f}")
        if late >= MIN_LOST and late >= LIMIT_SHARE * total:
            why.append(f"не хватило времени на {late} из {total}")
        if why:
            out.append((n, "; ".join(why)))
    return looked, out


def load_sent(path, day):
    if not path or not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as f:
        rows = [line.strip().split(",") for line in f]
    return {r[1] for r in rows if len(r) >= 2 and r[0] == day}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", required=True)
    ap.add_argument("--reports", required=True)
    ap.add_argument("--out", required=True, help="summary file; a section is appended")
    ap.add_argument("--sent", default="", help="marker file: day,niche of the messages already sent")
    ap.add_argument("--today", default="")
    ap.add_argument("--only", default="", help="space separated niche codes (retry run)")
    ap.add_argument("--telegram", action="store_true")
    a = ap.parse_args(argv)
    with open(a.registry, encoding="utf-8") as f:
        registry = json.load(f)
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(dt.timezone.utc).date()
    looked, found = check(registry, a.reports, today, set(a.only.split()) or None)
    lines = ["", "## Магазины (сколько прочитано по сравнению с обычным днём)"]
    if found:
        lines.append(f"🟠 Заметно меньше магазинов: {len(found)} ниш из {looked}, собранных сегодня.")
        lines += [f"- {n}: {p}" for n, p in found]
    else:
        lines.append(f"✅ В {looked} нишах, собранных сегодня, магазинов не меньше обычного.")
    with open(a.out, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"shops: {looked} niches looked at, {len(found)} with noticeably fewer shops")

    day = today.isoformat()
    sent = load_sent(a.sent, day)
    new = [(n, p) for n, p in found if n not in sent]
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    if a.telegram and tok and chat and new:
        text = (f"МАГАЗИНЫ {today:%d.%m}: собрано заметно меньше обычного\n"
                + "\n".join(f"• {n}: {p}" for n, p in new[:15])
                + (f"\n… и ещё {len(new) - 15}" if len(new) > 15 else ""))
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
        from storewatch.notify import send_telegram
        ok = send_telegram(tok, chat, text)
        print("telegram: sent" if ok else "telegram: not sent")
        if ok and a.sent:
            with open(a.sent, "a", encoding="utf-8") as f:
                f.writelines(f"{day},{n}\n" for n, _ in new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
