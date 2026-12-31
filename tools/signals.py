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
from array import array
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
    """-> ({store_url: {date: snapshot}}, store names, set of hash((store, key hash)) seen on or
    before `day` - WINDOW, i.e. items first seen at least WINDOW days ago).

    Memory-lean (fix 31.12.2026: the old loader kept every row of 33 days as Python objects and
    ran the runner out of memory on large niches such as sneakers, ~2.2M rows a day).
    Today's snapshot of a store is a dict hash(key) -> (price, compare_at, available, weight_g,
    vendor, product_title, variant_title). Every other day keeps only four packed arrays:
    hash(key), price, weight_g, available. Missing price/weight are stored as 0.0 (falsy, as None
    was). Per (store, date) the latest snapshot of the day wins, as before.
    """
    lo = day - dt.timedelta(days=days_back)
    old_cut = day - dt.timedelta(days=WINDOW)
    snaps = {}                         # (store, date) -> [taken_at, keys, prices, weights, avail, today]
    names, old = {}, set()
    intern = {}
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
            rd = csv.reader(fh)
            head = next(rd, None)
            if not head:
                continue
            col = {h: i for i, h in enumerate(head)}
            width = len(head)

            def ix(name):
                return col.get(name, width)    # missing column -> the padding cell ""

            i_ta, i_s, i_name, i_h, i_t, i_v = (ix("taken_at"), ix("store_url"), ix("store"), ix("handle"),
                                                ix("product_title"), ix("variant_title"))
            i_p, i_cp, i_av, i_w, i_ven = (ix("price"), ix("compare_at_price"), ix("available"),
                                           ix("weight_g"), ix("vendor"))
            for row in rd:
                if len(row) < width:
                    row = row + [""] * (width - len(row))
                row.append("")
                ta = row[i_ta]
                try:
                    d = dt.date.fromisoformat(ta[:10])
                except ValueError:
                    continue
                s = row[i_s]
                key = (row[i_h] or row[i_t], row[i_v])
                kh = hash(key)
                if d <= old_cut:
                    old.add(hash((s, kh)))
                if d < lo or d > day:
                    continue
                names[s] = row[i_name] or s
                slot = snaps.get((s, d))
                if slot is None:
                    slot = snaps[(s, d)] = [ta, array("q"), array("d"), array("d"), bytearray(),
                                            {} if d == day else None]
                elif ta < slot[0]:             # keep the latest snapshot of the day
                    continue
                elif ta > slot[0]:
                    slot[:] = [ta, array("q"), array("d"), array("d"), bytearray(),
                               {} if d == day else None]
                p = fnum(row[i_p])
                w = fnum(row[i_w])
                av = (row[i_av] or "1").strip() not in ("0", "false", "False")
                if d == day:
                    ven = row[i_ven].strip()
                    ven = intern.setdefault(ven, ven)
                    t = row[i_t]
                    t = intern.setdefault(t, t)
                    slot[5][kh] = (p, fnum(row[i_cp]), av, w, ven, t, key[1])
                else:
                    slot[1].append(kh)
                    slot[2].append(p or 0.0)
                    slot[3].append(w or 0.0)
                    slot[4].append(av)
    by_store = defaultdict(dict)
    for (s, d), slot in snaps.items():
        by_store[s][d] = slot
    snaps.clear()
    return by_store, names, old


class _Day:
    """Read view of one past day of one store: key hash -> (price, available, weight_g)."""
    __slots__ = ("idx", "p", "w", "a")

    def __init__(self, slot):
        self.idx = dict(zip(slot[1], range(len(slot[1]))))   # a repeated key: the last row wins
        self.p, self.w, self.a = slot[2], slot[3], slot[4]

    def __contains__(self, k):
        return k in self.idx

    def __len__(self):
        return len(self.idx)

    def __iter__(self):
        return iter(self.idx)

    def get(self, k):
        i = self.idx.get(k)
        if i is None:
            return None
        return (self.p[i], bool(self.a[i]), self.w[i])


def niche_signals(niche, path, day):
    by_store, names, old = load_niche(path, day, WINDOW + 3)
    out = {"omnibus": [], "omnibus_checked": 0, "omnibus_steady": 0, "omnibus_ready": False,
           "unavailable": 0, "unavailable_7d": 0, "unavail_by_store": {}, "unavail_by_brand": defaultdict(int),
           "shrink": [], "new": 0, "gone": 0, "assort_by_store": {}, "stores_today": 0}
    win = day - dt.timedelta(days=WINDOW)
    for s in list(by_store):
        slots = by_store.pop(s)            # free each store's history as soon as it is done
        if day not in slots:
            continue
        out["stores_today"] += 1
        today = slots.pop(day)[5]
        past = sorted(slots)
        days = {d: _Day(slots.pop(d)) for d in past}
        name = names.get(s, s)
        # a) Omnibus
        for k, (p, cp, av, w, v, t, var) in today.items():
            if not (p and cp and cp > p):
                continue
            if hash((s, k)) not in old:    # first seen less than WINDOW days ago
                continue
            out["omnibus_ready"] = True
            prices = []
            for d in past:
                if d < win:
                    continue
                r2 = days[d].get(k)
                if r2 and r2[0]:
                    prices.append(r2[0])
            if not prices:
                continue
            out["omnibus_checked"] += 1
            m30 = min(prices)
            if p >= m30:
                steady = max(prices) == m30 == p     # same "discounted" price all 30 days
                out["omnibus_steady"] += steady
                out["omnibus"].append({"store": name, "brand": v, "product": t, "variant": var,
                                       "price": p, "compare_at": cp, "min30": m30,
                                       "pattern": "permanent strike-through" if steady else "not a 30-day low"})
        # b) availability
        n_un = n_7 = 0
        for k, rec in today.items():
            if rec[2]:
                continue
            n_un += 1
            out["unavail_by_brand"][rec[4] or "?"] += 1
            run = 1
            for d in reversed(past):
                r2 = days[d].get(k)
                if r2 is None or r2[1]:
                    break
                run += 1
            n_7 += run >= 7
        out["unavailable"] += n_un
        out["unavailable_7d"] += n_7
        if n_un:
            out["unavail_by_store"][name] = {"unavailable": n_un, "7d_plus": n_7, "items": len(today)}
        # c) shrinkflation
        for k, (p, cp, av, w, v, t, var) in today.items():
            if not (p and w):
                continue
            for d in reversed(past):
                if d < win:
                    break
                r2 = days[d].get(k)
                if r2 and r2[0] and r2[2]:
                    p0, w0 = r2[0], r2[2]
                    if w <= w0 * 0.97 and (p / w) >= (p0 / w0) * 1.02:
                        out["shrink"].append({"store": name, "brand": v, "product": t, "variant": var,
                                              "weight_before": w0, "weight_now": w, "price_before": p0,
                                              "price_now": p, "since": d.isoformat()})
                    break
        # d) assortment
        if past:
            last = days[past[-1]]
            new = [k for k in today if k not in last]
            gone = []
            if len(past) >= 3:
                last3 = set(today) | set(last) | set(days[past[-2]])
                earlier = set()
                for d in past[:-2]:
                    earlier |= set(days[d])
                gone = [k for k in earlier if k not in last3]
            # a near-total drop means a failed read, not an assortment change
            if len(today) < 0.5 * len(last):
                new, gone = [], []
            out["new"] += len(new)
            out["gone"] += len(gone)
            if new or gone:
                out["assort_by_store"][name] = {"new": len(new), "gone": len(gone)}
        del days, today, slots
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
    try:
        import resource
        print(f"peak memory: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB", file=sys.stderr)
    except Exception:
        pass


if __name__ == "__main__":
    main()
