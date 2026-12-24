"""Price-drop alerts for ONE paying brand (plans Portfolio and Distributor: "email alert when a product drops more than 20%").

  read(pairs, brand, countries)  -> {key: offer}   newest good reading of every shop, in-stock offers of the brand
  detect(state, offers)          -> (drops, state) an offer more than 20% below its highest price of the last 7 days

One offer = one shop + one product variant, so different sizes or bottles never mix. Prices are compared in the shop's
own currency: a moving exchange rate is not a price drop. After an alert the lower price is the new starting point,
so the same drop is never sent twice. A fall of more than half is marked "check": often a wrong size or currency.
"""
import csv, io, os, sqlite3, sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brandmatch as B
import brand_report as R
import pet_index as P

DROP = 0.20
CHECK = 0.50              # a fall of more than half: listed apart, to be checked by hand
WINDOW = 7                # days
FIELDS = ["shop", "country", "product", "was_eur", "now_eur", "drop_pct", "was_read", "now_read", "check_first", "link"]


def variants(con, sid, brand):
    """Rows of one snapshot that belong to the brand (same rule as brand_report: brand field, else the title)."""
    want = B.norm_brand(brand)
    if not want:
        return
    seen = {}
    for vid, title, vt, vendor, handle, price, comp, avail, gtin in con.execute(
            "select variant_id, product_title, variant_title, vendor, handle, price, compare_at_price, available, gtin "
            "from variants where snapshot_id=?", (sid,)):
        k = (vendor or "").strip()
        b = seen.get(k)
        if b is None or not b:
            b = seen[k] = B.norm_brand(P.clean_vendor(vendor, title))
        if b != want:
            if not (b in B.SKIP_BRAND or len(b) < 2):
                continue
            words = " " + " ".join(B.re.findall(r"[a-z0-9]+", B.unaccent((title or "").lower()))) + " "
            if f" {want} " not in words:
                continue
        full = f"{title or ''} {'' if (vt or '').lower() in ('default title', 'default') else vt or ''}".strip()
        full = B.re.sub(r"^\s*ProductGroup\s+\d+\s*", "", full)
        if price and price > 0 and full and not P.junk_title(full):
            yield vid, full, handle or "", float(price), comp or 0, bool(avail), (gtin or "").strip()


def latest(con, market):
    """[(shop url, platform, snapshot id, day read)] of active shops."""
    stores = dict(con.execute("select url, platform from stores where active=1 and market=?", (market,)))
    last = {}
    for sid, url, at in con.execute("select id, store_url, taken_at from snapshots where status='ok' order by taken_at"):
        if url in stores:
            last[url] = (sid, at[:10])
    return [(u, stores[u], *v) for u, v in last.items()]


def link(url, platform, handle):
    return f"{url.rstrip('/')}/products/{handle}" if platform == "shopify" and handle else url


def read(pairs, brand, countries=None):
    want, rows, out = B.norm_brand(brand), [], {}
    for pair in pairs:
        db, market = pair.rsplit(":", 1)
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        for url, platform, sid, day in latest(con, market):
            cc = B.country(url, market)
            if countries and cc not in countries:
                continue
            rate = P.RATES.get(P.CURRENCY[cc]) if cc in P.CURRENCY else 1
            if not rate:
                continue                                     # no ECB rate: left out, as in the report
            for vid, full, handle, price, comp, avail, gtin in variants(con, sid, brand):
                if not avail:
                    continue
                s, n, tk = B.parse(full, want)
                row = (want, url, cc, gtin, s, n, tk, price / rate, comp / rate, full[:90])
                if R.kind(row) == "sample":
                    continue
                rows.append(row)
                out[f"{url}|{vid}"] = {"url": url, "shop": R.shop(url), "country": cc, "product": full[:120], "price": price,
                                       "eur": price / rate, "day": day, "link": link(url, platform, handle)}
        con.close()
    fix = R.euro_shops(rows)                                 # shops in non-euro countries that already show euros
    for o in out.values():
        o["eur"] *= fix.get(o["url"], 1)
    return out


def detect(state, offers):
    """state: {key: {"product": .., "seen": [[day, price], ..]}} as saved after the previous check."""
    new, drops = dict(state), []
    for key, o in offers.items():
        old = state.get(key)
        seen = old["seen"] if old and old["product"] == o["product"] else []     # another product under the same id
        if seen and seen[-1][0] >= o["day"] and seen[-1][1] == o["price"]:
            continue                                                               # the shop was not read again
        lo = (date.fromisoformat(o["day"]) - timedelta(days=WINDOW)).isoformat()
        recent = [x for x in seen if x[0] >= lo] or seen[-1:]                      # shop away for long: last known price
        if recent:
            day, ref = max(recent, key=lambda x: (x[1], x[0]))
            if o["price"] < ref * (1 - DROP) - 1e-6:
                part = o["price"] / ref
                drops.append({**o, "was": ref, "was_eur": o["eur"] / part, "was_day": day, "drop": 1 - part,
                              "check": part < 1 - CHECK})
                recent = []
        new[key] = {"product": o["product"], "seen": recent + [[o["day"], o["price"]]]}
    drops.sort(key=lambda d: (d["check"], -d["drop"], d["shop"], d["product"]))
    return drops, new


def prune(state, today, days=60):
    lo = (today - timedelta(days=days)).isoformat()
    return {k: v for k, v in state.items() if v["seen"][-1][0] >= lo}


def table(drops_by_brand):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["brand", *FIELDS])
    w.writeheader()
    for brand, drops in drops_by_brand.items():
        for d in drops:
            w.writerow({"brand": brand, "shop": d["shop"], "country": d["country"], "product": d["product"],
                        "was_eur": f"{d['was_eur']:.2f}", "now_eur": f"{d['eur']:.2f}", "drop_pct": f"{d['drop'] * 100:.0f}",
                        "was_read": d["was_day"], "now_read": d["day"], "check_first": "yes" if d["check"] else "",
                        "link": d["link"]})
    return buf.getvalue()


def text(drops_by_brand, top=30):
    out = []
    for brand, drops in drops_by_brand.items():
        for check, head in ((False, f"{brand}: price down more than 20%"),
                            (True, f"{brand}: down more than half, please check the shop's page first (often a wrong size)")):
            part = [d for d in drops if d["check"] == check]
            if not part:
                continue
            out.append(f"{head} ({len(part)})")
            for d in part[:top]:
                out.append(f"- {d['product']}\n  {d['shop']} ({d['country']}): €{d['was_eur']:.2f} -> €{d['eur']:.2f} "
                           f"(-{d['drop'] * 100:.0f}%), read {d['day']}\n  {d['link']}")
            if len(part) > top:
                out.append(f"... and {len(part) - top} more in the attached table")
            out.append("")
    return "\n".join(out).strip()
