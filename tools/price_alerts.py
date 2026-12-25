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
import brand_data as D
import brand_report as R
import pet_index as P

DROP = 0.20
CHECK = 0.50              # a fall of more than half: listed apart, to be checked by hand
WINDOW = 7                # days
FIELDS = ["shop", "country", "product", "was_eur", "now_eur", "drop_pct", "was_read", "now_read", "check_first", "link"]


def link(url, platform, handle):
    return f"{url.rstrip('/')}/products/{handle}" if platform == "shopify" and handle else url


def read(pairs, brand, countries=None):
    out = {}
    for pair in pairs:
        db, market = pair.rsplit(":", 1)
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        for url, platform, sid, day in D.latest(con, market):
            cc = D.country(url, market)
            rate = D.rate_of(cc)
            if not rate or countries and cc not in countries:      # no ECB rate: left out, as in the report
                continue
            for v in D.variants(con, sid, url, brand):
                r = D.row(brand, url, cc, v, rate)
                if v["in_stock"] and R.kind(r) != "sample":
                    out[f"{url}|{v['id']}"] = {"url": url, "shop": R.shop(url), "country": cc, "product": v["title"][:120],
                                               "size": "+".join(r[4]), "name": sorted(D.words(r) | {"#men" for w in r[6] & D.MEN} | {"#women" for w in r[6] & D.WOMEN}), "price": v["price"], "eur": r[7], "day": day,
                                               "link": link(url, platform, v["handle"])}
        con.close()
    return out


def fix_currency(drops, pairs, brand):
    """Shops in non-euro countries that already show euros. Looked up only when such a shop is in the alert."""
    if any(d["country"] in P.CURRENCY for d in drops):
        perfume = any(p.rsplit(":", 1)[1] == "perfume" for p in pairs)
        fix = R.euro_shops(D.load(pairs, brand)[0], perfume, R.other_brands(pairs, brand))
        for d in drops:
            d["eur"] *= fix.get(d["url"], 1)
            d["was_eur"] *= fix.get(d["url"], 1)
    return drops


def same(old, o):
    """Shops rename products, and give an old id to another product: only the same size and the same name words
    (without "eau de parfum", "spray" and the like) are the same product. Doubt = no alert."""
    a, b = set(old.get("name", [])), set(o.get("name", []))
    return old["product"] == o["product"] or bool(
        o.get("size") and old.get("size") == o["size"] and a and a == b)


def detect(state, offers):
    """state: {key: {"product": .., "seen": [[day, price], ..]}} as saved after the previous check."""
    new, drops = dict(state), []
    for key, o in offers.items():
        old = state.get(key)
        seen = old["seen"] if old and same(old, o) else []     # another product under the same id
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
        new[key] = {"product": o["product"], "size": o.get("size", ""), "name": o.get("name", []), "seen": recent + [[o["day"], o["price"]]]}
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
