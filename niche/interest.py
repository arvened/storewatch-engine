#!/usr/bin/env python3
"""Interest counter for the weekly summary: is anybody using what we publish?

Reads Cloudflare analytics for the last N days (default 7) and appends a short section
to the private summary (status/latest.md):

  * site visits and page views of eupriceindex.com (all subdomains, zone analytics)
  * downloads of the Claude plugins (/plugins/*.zip)
  * requests to our Workers (feeds for plugins and clients, the 18+ page)

    python niche/interest.py --out data/status/latest.md [--days 7] [--zone eupriceindex.com]

Needs CLOUDFLARE_API_TOKEN with read access to analytics (Account Analytics: Read and
Zone Analytics: Read). Without it the section says what is missing and the run still
succeeds: the summary is the main output. Counts only, no addresses or visitors.
Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://api.cloudflare.com/client/v4"
GQL = API + "/graphql"


class CfError(Exception):
    pass


def _call(url, token, body=None, opener=urllib.request.urlopen):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with opener(req, timeout=30) as r:
            out = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise CfError(f"HTTP {e.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise CfError(type(e).__name__) from None
    if isinstance(out, dict) and out.get("errors"):
        msg = out["errors"][0].get("message", "error") if isinstance(out["errors"][0], dict) else "error"
        raise CfError(str(msg)[:120])
    return out


def ids(token, zone_name, opener=urllib.request.urlopen):
    """Account id (env CLOUDFLARE_ACCOUNT_ID wins) and zone id of zone_name."""
    acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
    zone = ""
    try:
        z = _call(f"{API}/zones?name={zone_name}", token, opener=opener).get("result") or []
        if z:
            zone = z[0].get("id", "")
            acc = acc or (z[0].get("account") or {}).get("id", "")
    except CfError:
        pass
    if not acc:
        try:
            a = _call(f"{API}/accounts", token, opener=opener).get("result") or []
            acc = a[0].get("id", "") if a else ""
        except CfError:
            pass
    return acc, zone


ZONE_Q = """query($z:String!,$d0:Date!,$d1:Date!){viewer{zones(filter:{zoneTag:$z}){
 httpRequests1dGroups(limit:31,filter:{date_geq:$d0,date_leq:$d1}){sum{requests pageViews} uniq{uniques}}}}}"""

PLUGIN_Q = """query($z:String!,$t0:Time!,$t1:Time!){viewer{zones(filter:{zoneTag:$z}){
 httpRequestsAdaptiveGroups(limit:50,filter:{datetime_geq:$t0,datetime_leq:$t1,
  clientRequestPath_like:"/plugins/%.zip",edgeResponseStatus:200}){count dimensions{clientRequestPath}}}}}"""

WORKER_Q = """query($a:String!,$d0:Date!,$d1:Date!){viewer{accounts(filter:{accountTag:$a}){
 workersInvocationsAdaptive(limit:100,filter:{date_geq:$d0,date_leq:$d1}){sum{requests} dimensions{scriptName}}}}}"""


def collect(token, zone_name, days, today, opener=urllib.request.urlopen):
    """Returns dict with keys site, plugins, workers; a value is a dict or an error string."""
    d1 = today - dt.timedelta(days=1)          # whole days only
    d0 = today - dt.timedelta(days=days)
    acc, zone = ids(token, zone_name, opener)
    res = {}
    if zone:
        try:
            g = _call(GQL, token, {"query": ZONE_Q, "variables": {
                "z": zone, "d0": d0.isoformat(), "d1": d1.isoformat()}}, opener)
            rows = g["data"]["viewer"]["zones"][0]["httpRequests1dGroups"]
            res["site"] = {"views": sum(r["sum"]["pageViews"] for r in rows),
                           "visitors": sum(r["uniq"]["uniques"] for r in rows)}
        except (CfError, KeyError, IndexError, TypeError) as e:
            res["site"] = f"нет данных ({e})"
        try:
            # adaptive data on the free plan reaches back only a few days: ask what it has
            t0 = dt.datetime.combine(max(d0, today - dt.timedelta(days=3)), dt.time(), dt.timezone.utc)
            t1 = dt.datetime.combine(today, dt.time(), dt.timezone.utc)
            g = _call(GQL, token, {"query": PLUGIN_Q, "variables": {
                "z": zone, "t0": t0.isoformat().replace("+00:00", "Z"),
                "t1": t1.isoformat().replace("+00:00", "Z")}}, opener)
            rows = g["data"]["viewer"]["zones"][0]["httpRequestsAdaptiveGroups"]
            per = {}
            for r in rows:
                name = r["dimensions"]["clientRequestPath"].rsplit("/", 1)[-1]
                per[name] = per.get(name, 0) + int(r["count"])
            res["plugins"] = {"files": per, "since": t0.date()}
        except (CfError, KeyError, IndexError, TypeError) as e:
            res["plugins"] = f"нет данных ({e})"
    else:
        res["site"] = res["plugins"] = "нет доступа к зоне eupriceindex.com"
    if acc:
        try:
            g = _call(GQL, token, {"query": WORKER_Q, "variables": {
                "a": acc, "d0": d0.isoformat(), "d1": d1.isoformat()}}, opener)
            rows = g["data"]["viewer"]["accounts"][0]["workersInvocationsAdaptive"]
            per = {}
            for r in rows:
                n = r["dimensions"]["scriptName"]
                per[n] = per.get(n, 0) + int(r["sum"]["requests"])
            res["workers"] = per
        except (CfError, KeyError, IndexError, TypeError) as e:
            res["workers"] = f"нет данных ({e})"
    else:
        res["workers"] = "нет доступа к аккаунту"
    return res, d0, d1


def render(res, d0, d1):
    out = ["", f"## Интерес к проекту за {d0:%d.%m}–{d1:%d.%m}", ""]
    s = res.get("site")
    out.append(f"- Сайт eupriceindex.com: {s['views']} просмотров страниц, {s['visitors']} уникальных посетителей"
               if isinstance(s, dict) else f"- Сайт: {s}")
    p = res.get("plugins")
    if isinstance(p, dict):
        total = sum(p["files"].values())
        parts = ", ".join(f"{k} — {v}" for k, v in sorted(p["files"].items())) or "нет"
        out.append(f"- Скачивания плагинов с {p['since']:%d.%m}: {total} ({parts})")
    else:
        out.append(f"- Скачивания плагинов: {p}")
    w = res.get("workers")
    if isinstance(w, dict):
        parts = ", ".join(f"{k} — {v}" for k, v in sorted(w.items())) or "нет запросов"
        out.append(f"- Запросы к нашим сервисам: {parts}")
    else:
        out.append(f"- Запросы к сервисам: {w}")
    if any(isinstance(x, str) for x in (s, p, w)):
        out.append("- Если «нет доступа»: токену CLOUDFLARE_API_TOKEN нужны права "
                   "Account Analytics: Read и Zone Analytics: Read.")
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, help="summary file to append to")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--zone", default="eupriceindex.com")
    a = ap.parse_args(argv)
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    today = dt.datetime.now(dt.timezone.utc).date()
    if token:
        res, d0, d1 = collect(token, a.zone, a.days, today)
    else:
        d0, d1 = today - dt.timedelta(days=a.days), today - dt.timedelta(days=1)
        res = {k: "токен Cloudflare не задан" for k in ("site", "plugins", "workers")}
    with open(a.out, "a", encoding="utf-8") as f:
        f.write(render(res, d0, d1))
    print("interest: written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
