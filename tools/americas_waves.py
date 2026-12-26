"""Precivista: switch on the next wave of countries by itself, one per night, only after a clean night.

Decision 26.12.2026 (Eduard: «Да, всё три»): instead of one pull request per country, Eduard merges the
schedule once (us/waves.json in the private data repo, "auto": true) and the Americas run switches on the
next wave itself. It replaces the rule «каждая волна отдельным PR» (25.12.2026); the order of the waves is
the "wave" field of us/niches.json, as before.

Runs in collect-americas.yml after the archive control, before the summary is saved (the change to
us/niches.json is committed together with the summary). It switches a wave on only when ALL of these hold:
  - us/waves.json exists and has "auto": true (no file = nothing happens, the engine change is inert);
    optional "start_wave": waves below it are switched on by hand (a wave already prepared by a PR),
    optional "max_wave": waves above it are never switched on by itself;
  - this is the normal night run (not a retry, not "only", not "check");
  - the archive control ran and found 0 gaps, and no automatic retry was needed today
    (a night that needed a retry is not a clean night);
  - nothing was switched on today already (the backup run at 11:47 Kyiv cannot add a second wave);
  - every store file of the next wave exists and is not empty.
Otherwise it pauses: the next wave stays off and one line goes to us/status/latest.md (and to Telegram when
the pause is new). It never switches anything off and never touches history, databases or R2.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def next_wave(reg, max_wave=None):
    """Smallest wave number that still has a niche switched off (and is not above max_wave)."""
    off = sorted({e.get("wave") for e in reg.get("niches", [])
                  if not e.get("on") and isinstance(e.get("wave"), int)})
    if max_wave is not None:
        off = [w for w in off if w <= max_wave]
    return off[0] if off else None


def decide(reg, waves, gaps, retry_today, run_kind, state, today, root="."):
    """Return (action, wave, ids, reason). action: 'off' | 'pause' | 'done' | 'enable'."""
    if not waves or waves.get("auto") is not True:
        return "off", None, [], "автоволны выключены (нет us/waves.json с auto: true)"
    if run_kind != "night":
        return "off", None, [], "не ночной запуск (повтор, only или check)"
    w = next_wave(reg, waves.get("max_wave"))
    if w is None:
        return "done", None, [], "все волны уже включены"
    if isinstance(waves.get("start_wave"), int) and w < waves["start_wave"]:
        return "off", w, [], f"волна {w} включается вручную (автоволны начинаются с {waves['start_wave']})"
    ids = [e["id"] for e in reg["niches"] if e.get("wave") == w and not e.get("on")]
    if state.get("last_enabled") == today:
        return "pause", w, ids, f"сегодня волна {state.get('last_wave')} уже включена, следующая завтра"
    if gaps != "0":
        return "pause", w, ids, "пропуски в архиве этой ночью" if gaps else "контроль архива не отработал"
    if retry_today:
        return "pause", w, ids, "этой ночью понадобился автоповтор, ночь не чистая"
    missing = []
    for e in reg["niches"]:
        if e["id"] in ids:
            p = os.path.join(root, e.get("stores", ""))
            if not e.get("stores") or not os.path.isfile(p) or os.path.getsize(p) == 0:
                missing.append(e["id"])
    if missing:
        return "pause", w, ids, "нет списка магазинов: " + ", ".join(missing)
    return "enable", w, ids, "ночь чистая"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data", help="checkout of the private data repo")
    ap.add_argument("--sub", default="us")
    ap.add_argument("--gaps", default="", help="archive control output: number of gaps ('' = did not run)")
    ap.add_argument("--run-kind", default="night", help="night | retry | only | check")
    ap.add_argument("--today", default=dt.date.today().isoformat())
    ap.add_argument("--summary", help="append one line to this markdown file")
    ap.add_argument("--telegram", action="store_true")
    a = ap.parse_args(argv)

    base = os.path.join(a.data, a.sub)
    reg_path = os.path.join(base, "niches.json")
    reg = load(reg_path)
    waves = load(os.path.join(base, "waves.json"))
    state_path = os.path.join(base, "status", "waves-state.json")
    state = load(state_path, {}) or {}
    retry_today = False
    try:
        with open(os.path.join(base, "status", "retry.csv"), encoding="utf-8") as f:
            retry_today = any(line.startswith(a.today + ",") for line in f)
    except FileNotFoundError:
        pass

    action, w, ids, reason = decide(reg, waves, a.gaps, retry_today, a.run_kind, state, a.today, root=a.data)
    # public log: no niche codes (they stay in the private summary and in Telegram)
    print(f"waves: {action} {w or ''} ({len(ids)} niches)")
    if action == "off":
        return 0

    line = None
    tg = None
    if action == "enable":
        for e in reg["niches"]:
            if e["id"] in ids:
                e["on"] = True
        with open(reg_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(reg, indent=2, ensure_ascii=False) + "\n")
        state.update({"last_enabled": a.today, "last_wave": w, "paused": None})
        line = f"- Волны Precivista: включена волна {w} ({', '.join(ids)}), первый сбор следующей ночью."
        tg = f"Precivista: ночь чистая, сам включил волну {w}: {', '.join(ids)}. Первый сбор следующей ночью."
    elif action == "pause":
        line = f"- Волны Precivista: пауза, волна {w} ({', '.join(ids)}) не включена: {reason}."
        if state.get("paused") != f"{a.today}:{reason}" and not reason.startswith("сегодня волна"):
            tg = f"Precivista: волна {w} не включена ({reason}). Включится сама после чистой ночи."
        state["paused"] = f"{a.today}:{reason}"
    elif action == "done":
        if state.get("done") != True:
            line = "- Волны Precivista: все волны включены, автоволны больше ничего не делают."
        state["done"] = True

    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
    if line and a.summary:
        with open(a.summary, "a", encoding="utf-8") as f:
            f.write("\n## Волны\n" + line + "\n")
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if a.telegram and tg and tok and chat:
        try:
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            from storewatch.notify import send_telegram
            send_telegram(tok, chat, tg)
        except Exception as exc:  # a message must never fail the run
            print(f"telegram skipped: {type(exc).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
