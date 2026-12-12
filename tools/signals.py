"""Closed daily summary of four "beyond price" signals (decision 13.12.2026, 00:40 / 00:50).

Reads history/<niche>/*.csv.gz from the private data repo and writes
status/signals/<date>.json plus one line for status/latest.md. Nothing here is published.
Shop names appear only in this internal file.

Signals
  a) omnibus      - offer shows compare_at_price > price while price >= the lowest price of the
                    same item in the same shop over the previous 30 days ("probable violation").
                    Counted only for items first seen >= 30 days before the date.
  b) unavailable  - available=0 today; consecutive days unavailable, by shop and brand.
  c) shrinkflation- same shop+handle+variant (or gtin): weight_g down >= 3% vs the last known
                    weight in 30 days, while price per gram rose >= 2%.
  d) assortment   - new items (not there at the shop's previous collection) and gone items
                    (absent from the shop's last 3 collections, present before).

Usage: python tools/signals.py <data_dir> [YYYY-MM-DD]
"""
import csv, gzip, json, os, sys, datetime as dt
from collections import defaultdict

SKIP = {"alerts", "outreach", "radar", "radar-adult", "test", "context"}
WINDOW = 30
TOP = 25


def fnum(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def load_niche(path, day, days_back):
    """-> {store_url: {date: {key: row}}}, store names, first-seen date per key."""
    lo = day - dt.timedelta(days=days_back)
    snaps = defaultdict(dict)          # (store, date) -> (taken_at, {key: rec})
    names, first = {}, {}
    files = sorted(f for f in os.listdir(path) if f.endswith(".csv.gz"))
    for f in files:
        if not f.startswith("backfill"):
            try:
                fd = dt.date.fromisoformat(f[:10])
            except ValueError:
                continue
            if fd < lo - dt.timedelta(days=1) or fd > day + dt.timedelta(days=1):
                continue
        with gzip.open(os.path.join(path, f), "rt", encoding="utf-8", errors="replace") as fh:
            for r in csv.DictReader(fh):
                ta = r.get("taken_at") or ""
                try:
                    d = dt.date.fromisoformat(ta[:10])
                except ValueError:
                    continue
                s = r.get("store_url") or ""
                key = (r.get("handle") or r.get("product_title") or "", r.get("variant_title") or "")
                fk = (s, key)
                if fk not in first or d < first[fk]:
                    first[fk] = d
                if d < lo or d > day:
                    continue
                names[s] = r.get("store") or s
                slot = snaps[(s, d)]
                cur = slot.get("_t")
                if cur is not None and ta < cur:      # keep the latest snapshot of the day
                    continue
                if cur is not None and ta > cur:
                    slot.clear()
                slot["_t"] = ta
                slot[key] = (fnum(r.get("price")), fnum(r.get("compare_at_price")),
                             (r.get("available") or "1").strip() not in ("0", "false", "False"),
                             fnum(r.get("weight_g")), (r.get("vendor") or "").strip(),
                             (r.get("gtin") or "").strip(), r.get("product_title") or "")
    by_store = defaultdict(dict)
    for (s, d), slot in snaps.items():
        slot.pop("_t", None)
        by_store[s][d] = slot
    return by_store, names, first


def niche_signals(niche, path, day):
    by_store, names, first = load_niche(path, day, WINDOW + 3)
    out = {"omnibus": [], "omnibus_checked": 0, "omnibus_steady": 0, "omnibus_ready": False,
           "unavailable": 0, "unavailable_7d": 0, "unavail_by_store": {}, "unavail_by_brand": defaultdict(int),
           "shrink": [], "new": 0, "gone": 0, "assort_by_store": {}, "stores_today": 0}
    for s, days in by_store.items():
        if day not in days:
            continue
        out["stores_today"] += 1
        today = days[day]
        past = sorted(d for d in days if d < day)
        name = names.get(s, s)
        # a) Omnibus
        for key, (p, cp, av, w, v, g, t) in today.items():
            if not (p and cp and cp > p):
                continue
            if first.get((s, key), day) > day - dt.timedelta(days=WINDOW):
                continue
            out["omnibus_ready"] = True
            prices = [days[d][key][0] for d in past if d >= day - dt.timedelta(days=WINDOW)
                      and key in days[d] and days[d][key][0]]
            if not prices:
                continue
            out["omnibus_checked"] += 1
            m30 = min(prices)
            if p >= m30:
                steady = max(prices) == m30 == p     # same "discounted" price all 30 days
                out["omnibus_steady"] += steady
                out["omnibus"].append({"store": name, "brand": v, "product": t, "variant": key[1],
                                       "price": p, "compare_at": cp, "min30": m30,
                                       "pattern": "permanent strike-through" if steady else "not a 30-day low"})
        # b) availability
        n_un = n_7 = 0
        for key, rec in today.items():
            if rec[2]:
                continue
            n_un += 1
            out["unavail_by_brand"][rec[4] or "?"] += 1
            run = 1
            for d in reversed(past):
                r2 = days[d].get(key)
                if r2 is None or r2[2]:
                    break
                run += 1
            n_7 += run >= 7
        out["unavailable"] += n_un
        out["unavailable_7d"] += n_7
        if n_un:
            out["unavail_by_store"][name] = {"unavailable": n_un, "7d_plus": n_7, "items": len(today)}
        # c) shrinkflation
        for key, (p, cp, av, w, v, g, t) in today.items():
            if not (p and w):
                continue
            for d in reversed(past):
                if d < day - dt.timedelta(days=WINDOW):
                    break
                r2 = days[d].get(key)
                if r2 and r2[0] and r2[3]:
                    p0, w0 = r2[0], r2[3]
                    if w <= w0 * 0.97 and (p / w) >= (p0 / w0) * 1.02:
                        out["shrink"].append({"store": name, "brand": v, "product": t, "variant": key[1],
                                              "weight_before": w0, "weight_now": w, "price_before": p0,
                                              "price_now": p, "since": d.isoformat()})
                    break
        # d) assortment
        if past:
            new = [k for k in today if k not in days[past[-1]]]
            gone = []
            if len(past) >= 3:
                last3 = set(today) | set(days[past[-1]]) | set(days[past[-2]])
                earlier = set()
                for d in past[:-2]:
                    earlier |= set(days[d])
                gone = [k for k in earlier if k not in last3]
            # a near-total drop means a failed read, not an assortment change
            if len(today) < 0.5 * len(days[past[-1]]):
                new, gone = [], []
            out["new"] += len(new)
            out["gone"] += len(gone)
            if new or gone:
                out["assort_by_store"][name] = {"new": len(new), "gone": len(gone)}
    out["unavail_by_brand"] = dict(sorted(out["unavail_by_brand"].items(), key=lambda x: -x[1])[:TOP])
    return out


def main():
    data = sys.argv[1]
    day = dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else dt.datetime.utcnow().date()
    hist = os.path.join(data, "history")
    res, tot = {}, defaultdict(int)
    for n in sorted(os.listdir(hist)):
        p = os.path.join(hist, n)
        if n in SKIP or not os.path.isdir(p):
            continue
        try:
            r = niche_signals(n, p, day)
        except Exception as e:              # one bad niche never stops the summary
            res[n] = {"error": str(e)[:200]}
            continue
        if not r["stores_today"]:
            continue
        tot["omnibus"] += len(r["omnibus"]); tot["omnibus_checked"] += r["omnibus_checked"]
        tot["omnibus_ready_niches"] += r["omnibus_ready"]; tot["omnibus_steady"] += r["omnibus_steady"]
        tot["unavailable"] += r["unavailable"]; tot["unavailable_7d"] += r["unavailable_7d"]
        tot["shrink"] += len(r["shrink"]); tot["new"] += r["new"]; tot["gone"] += r["gone"]
        tot["niches"] += 1
        r["omnibus_count"] = len(r["omnibus"]); r["shrink_count"] = len(r["shrink"])
        r["omnibus"] = r["omnibus"][:TOP]; r["shrink"] = r["shrink"][:TOP]
        res[n] = r
    doc = {"date": day.isoformat(), "internal_only": True,
           "note": "Closed summary. Omnibus = probable violation, not a finding. Not for publication.",
           "totals": dict(tot), "niches": res}
    os.makedirs(os.path.join(data, "status", "signals"), exist_ok=True)
    with open(os.path.join(data, "status", "signals", f"{day}.json"), "w") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)
    om = (f"{tot['omnibus']} вероятных из {tot['omnibus_checked']} проверенных скидок "
          f"(постоянная «скидка» 30 дней — {tot['omnibus_steady']}; ниш с 30 днями истории — {tot['omnibus_ready_niches']})"
          if tot["omnibus_ready_niches"] else "копим историю (нужно 30 дней)")
    line = (f"**Сигналы «кроме цены» ({day}, закрыто):** Omnibus — {om}; нет в наличии — "
            f"{tot['unavailable']} вариантов (7+ дней — {tot['unavailable_7d']}); шринкфляция — {tot['shrink']}; "
            f"ассортимент — +{tot['new']} / −{tot['gone']}; ниш — {tot['niches']}. "
            f"Подробно: status/signals/{day}.json")
    print(line)
    with open(os.path.join(data, "status", "signals", "line.txt"), "w") as fh:
        fh.write(line + "\n")


if __name__ == "__main__":
    main()
