#!/usr/bin/env python3
"""Who visits eupriceindex.com: countries, sources, pages, browsers, devices, bots.

One-off / on-demand report from Cloudflare analytics (aggregates only, no addresses).

    python niche/audience.py --out data/status/audience.md [--days 7] [--zone eupriceindex.com]

Needs CLOUDFLARE_API_TOKEN with Zone Analytics: Read. Every block is queried separately:
a block Cloudflare refuses (plan limits, unknown field) is reported and the rest still prints.
Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from interest import GQL, CfError, _call, ids  # noqa: E402

DAILY_Q = """query($z:String!,$d0:Date!,$d1:Date!){viewer{zones(filter:{zoneTag:$z}){
 httpRequests1dGroups(limit:31,filter:{date_geq:$d0,date_leq:$d1}){dimensions{date}
  sum{requests pageViews countryMap{clientCountryName requests}
      browserMap{uaBrowserFamily pageViews}}
  uniq{uniques}}}}}"""

# Adaptive (sampled) data: free plan keeps a few days and allows about one day per query.
ADAPT_Q = """query($z:String!,$t0:Time!,$t1:Time!){viewer{zones(filter:{zoneTag:$z}){
 %s:httpRequestsAdaptiveGroups(limit:%d,orderBy:[count_DESC],filter:{datetime_geq:$t0,datetime_lt:$t1,
  edgeResponseContentTypeName:"html"}){count dimensions{%s}}}}}"""

ADAPT_BLOCKS = [
    ("hosts", "clientRequestHTTPHost", 15, "Поддомены (html-страницы)"),
    ("pages", "clientRequestPath", 25, "Страницы"),
    ("refs", "clientRefererHost", 20, "Откуда пришли (сайт-источник)"),
    ("countries", "clientCountryName", 20, "Страны (html-страницы)"),
    ("devices", "clientDeviceType", 10, "Устройства"),
    ("agents", "userAgent", 25, "Программы-посетители (User-Agent)"),
]

BOT_WORDS = ("bot", "crawl", "spider", "slurp", "python", "curl", "wget", "go-http", "headless",
             "gptbot", "claude", "perplexity", "bytespider", "ahrefs", "semrush", "facebookexternalhit",
             "java/", "okhttp", "axios", "node-fetch", "scrapy", "httpclient", "preview")


def is_bot(ua: str) -> bool:
    u = (ua or "").lower()
    return not u or any(w in u for w in BOT_WORDS)


def daily(token, zone, d0, d1):
    g = _call(GQL, token, {"query": DAILY_Q, "variables": {"z": zone, "d0": d0.isoformat(), "d1": d1.isoformat()}})
    rows = g["data"]["viewer"]["zones"][0]["httpRequests1dGroups"]
    out = {"days": [], "countries": {}, "browsers": {}}
    for r in sorted(rows, key=lambda x: x["dimensions"]["date"]):
        s = r["sum"]
        out["days"].append((r["dimensions"]["date"], s["requests"], s["pageViews"], r["uniq"]["uniques"]))
        for c in s.get("countryMap") or []:
            out["countries"][c["clientCountryName"]] = out["countries"].get(c["clientCountryName"], 0) + c["requests"]
        for b in s.get("browserMap") or []:
            out["browsers"][b["uaBrowserFamily"]] = out["browsers"].get(b["uaBrowserFamily"], 0) + b["pageViews"]
    return out


def adaptive(token, zone, alias, field, limit, t0, t1):
    q = ADAPT_Q % (alias, limit, field)
    g = _call(GQL, token, {"query": q, "variables": {
        "z": zone, "t0": t0.isoformat().replace("+00:00", "Z"), "t1": t1.isoformat().replace("+00:00", "Z")}})
    rows = g["data"]["viewer"]["zones"][0][alias]
    return {(r["dimensions"].get(field) or "(нет)"): int(r["count"]) for r in rows}


def top(d, n=15):
    return sorted(d.items(), key=lambda kv: -kv[1])[:n]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--adaptive-days", type=int, default=3)
    ap.add_argument("--zone", default="eupriceindex.com")
    a = ap.parse_args(argv)
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    today = dt.datetime.now(dt.timezone.utc).date()
    d1, d0 = today - dt.timedelta(days=1), today - dt.timedelta(days=a.days)
    L = [f"# Кто заходит на сайт — отчёт {today:%d.%m.%Y}", "",
         "Источник: аналитика Cloudflare, только суммы (без адресов).", ""]
    if not token:
        L.append("Нет CLOUDFLARE_API_TOKEN.")
        return write(a.out, L)
    _, zone = ids(token, a.zone)
    if not zone:
        L.append("Нет доступа к зоне.")
        return write(a.out, L)

    L += [f"## По дням {d0:%d.%m}–{d1:%d.%m} (все запросы, данные полные)", "",
          "| день | запросов | просмотров страниц | уникальных |", "|---|---|---|---|"]
    try:
        d = daily(token, zone, d0, d1)
        for day, req, pv, un in d["days"]:
            L.append(f"| {day} | {req} | {pv} | {un} |")
        L += ["", "**Страны (все запросы):** " + ", ".join(f"{k} {v}" for k, v in top(d["countries"], 20)), "",
              "**Браузеры (просмотры страниц):** " + ", ".join(f"{k} {v}" for k, v in top(d["browsers"], 15)), ""]
    except (CfError, KeyError, IndexError, TypeError) as e:
        L += [f"нет данных ({e})", ""]

    # adaptive: day by day, newest first, summed
    sums = {b[0]: {} for b in ADAPT_BLOCKS}
    errs, got_days = {}, []
    for k in range(1, a.adaptive_days + 1):
        t1 = dt.datetime.combine(today - dt.timedelta(days=k - 1), dt.time(), dt.timezone.utc)
        t0 = t1 - dt.timedelta(days=1)
        ok = False
        for alias, field, limit, _ in ADAPT_BLOCKS:
            try:
                for key, n in adaptive(token, zone, alias, field, limit, t0, t1).items():
                    sums[alias][key] = sums[alias].get(key, 0) + n
                ok = True
            except (CfError, KeyError, IndexError, TypeError) as e:
                errs.setdefault(alias, str(e))
        if ok:
            got_days.append(t0.date())
    span = f"{min(got_days):%d.%m}–{max(got_days):%d.%m}" if got_days else "нет дней"
    L += [f"## Подробно за {span} (выборка Cloudflare, только html-страницы)", ""]
    ag = sums["agents"]
    if ag:
        bots = sum(v for k, v in ag.items() if is_bot(k))
        total = sum(ag.values())
        L += [f"**Боты/программы среди топ-{len(ag)} User-Agent:** {bots} из {total} просмотров "
              f"({round(100 * bots / total) if total else 0}%)", ""]
    for alias, field, limit, title in ADAPT_BLOCKS:
        L.append(f"### {title}")
        if sums[alias]:
            for key, n in top(sums[alias], limit):
                mark = " [бот]" if alias == "agents" and is_bot(key) else ""
                L.append(f"- {n} — {key[:140]}{mark}")
        else:
            L.append(f"- нет данных ({errs.get(alias, 'пусто')})")
        L.append("")
    return write(a.out, L)


def write(path, lines):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"written {path}: {len(lines)} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
