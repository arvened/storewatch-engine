"""Weekly report for ONE paying brand (paid product: shop names are shown — decision 13.12.2026).

Usage:
  RATES='{"PLN":4.25,...}' python3 brand_report.py OUT_DIR "Brand name" [--prev PREV_OFFERS.csv] [--countries DE,FR] \
      db:market [db:market ...]
Writes OUT_DIR/report.html (opens on a phone, no scripts, no outside links) and OUT_DIR/offers.csv,
prints a one-line JSON summary (counts only) to stdout.

Report parts (as promised on eupriceindex.com/brands/):
  coverage (shops, countries, offers) · same product, different price (largest gaps) ·
  price level by country · discounting · changes since last week (when PREV_OFFERS.csv is given).
"""
import csv, html, io, json, os, statistics as st, sys
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brandmatch as B
import pet_index as P

TOP_GAPS = 25


def shop(url):
    h = (urlparse(url if "//" in url else "//" + url).hostname or url).lower()
    return h[4:] if h.startswith("www.") else h


def brand_rows(rows, brand):
    want = B.norm_brand(brand)
    return [r for r in rows if r[0] == want]


def offers(rows, day):
    """One line per offer, sorted, for offers.csv and the week-on-week comparison."""
    out = []
    for b, url, cc, gtin, sz, n, tk, price, comp, title in rows:
        out.append({"shop": shop(url), "country": cc, "product": title, "size": P.human_size(sz),
                    "barcode": gtin, "price_eur": f"{price:.2f}",
                    "old_price_eur": f"{comp:.2f}" if comp and comp > price else "",
                    "in_stock": "yes", "checked": day})
    out.sort(key=lambda o: (o["product"].lower(), o["country"], o["shop"]))
    return out


def gaps(rows):
    """Same product in 2+ shops: cheapest vs dearest."""
    res = []
    for cl in B.cluster(rows):
        for part in P.refine(cl):
            by_shop = {}
            for r in part:
                k = shop(r[1])
                if k not in by_shop or r[7] < by_shop[k][7]:
                    by_shop[k] = r
            if len(by_shop) < 2:
                continue
            lo = min(by_shop.values(), key=lambda r: r[7])
            hi = max(by_shop.values(), key=lambda r: r[7])
            if lo[7] <= 0:
                continue
            res.append({"product": P.label(lo[9], P.human_size(lo[4])), "shops": len(by_shop),
                        "low": lo[7], "low_shop": shop(lo[1]), "low_cc": lo[2],
                        "high": hi[7], "high_shop": shop(hi[1]), "high_cc": hi[2],
                        "gap_pct": (hi[7] / lo[7] - 1) * 100, "rows": part})
    res.sort(key=lambda g: g["gap_pct"], reverse=True)
    return res


def country_levels(gs):
    """Price level by country: for products sold in 2+ countries, a country's price vs the product's median."""
    ratios = defaultdict(list)
    for g in gs:
        by_cc = defaultdict(list)
        for r in g["rows"]:
            if r[2] != "EU":
                by_cc[r[2]].append(r[7])
        if len(by_cc) < 2:
            continue
        med = st.median([p for ps in by_cc.values() for p in ps])
        for cc, ps in by_cc.items():
            ratios[cc].append(st.median(ps) / med)
    return {cc: {"index_pct": round((st.median(v) - 1) * 100, 1), "products": len(v)}
            for cc, v in sorted(ratios.items()) if len(v) >= 2}


def changes(cur, prev_path):
    if not prev_path or not os.path.exists(prev_path):
        return None
    with open(prev_path, newline="", encoding="utf-8") as f:
        prev = {(o["shop"], o["product"], o["size"]): o for o in csv.DictReader(f)}
    now = {(o["shop"], o["product"], o["size"]): o for o in cur}
    up = down = 0
    moves = []
    for k, o in now.items():
        if k in prev:
            a, b = float(prev[k]["price_eur"]), float(o["price_eur"])
            if a > 0 and abs(b / a - 1) >= 0.01:
                up += b > a
                down += b < a
                moves.append((abs(b / a - 1), k, a, b))
    moves.sort(reverse=True)
    return {"new": len(now.keys() - prev.keys()), "gone": len(prev.keys() - now.keys()),
            "up": up, "down": down, "top": moves[:10]}


def render(brand, day, rows, offs, gs, levels, chg):
    e = html.escape
    shops = {o["shop"] for o in offs}
    ccs = sorted({o["country"] for o in offs if o["country"] != "EU"})
    disc = [o for o in offs if o["old_price_eur"]]
    depth = [1 - float(o["price_eur"]) / float(o["old_price_eur"]) for o in disc]
    by_cc = defaultdict(lambda: [set(), 0])
    for o in offs:
        by_cc[o["country"]][0].add(o["shop"])
        by_cc[o["country"]][1] += 1
    p = [f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(brand)} — EU Price Index weekly report</title>
<style>body{{font:15px/1.45 -apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:860px;margin:0 auto;padding:16px;color:#1d1d1f}}
h1{{font-size:22px;margin:0 0 4px}}h2{{font-size:17px;margin:28px 0 8px}}table{{border-collapse:collapse;width:100%;font-size:13px}}
td,th{{border-bottom:1px solid #e5e5e5;padding:5px 6px;text-align:left;vertical-align:top}}th{{color:#666;font-weight:600}}
.n{{text-align:right;white-space:nowrap}}.k{{display:inline-block;margin:0 18px 8px 0}}.k b{{display:block;font-size:22px}}
.muted{{color:#777;font-size:13px}}</style></head><body>
<h1>{e(brand)}: weekly price report</h1><div class="muted">EU Price Index · data read {e(day)} · prices in EUR at the ECB rate</div>
<h2>Coverage</h2>
<div><span class="k"><b>{len(shops)}</b>shops</span><span class="k"><b>{len(ccs)}</b>countries</span>
<span class="k"><b>{len(offs)}</b>offers</span></div>
<table><tr><th>Country</th><th class="n">Shops</th><th class="n">Offers</th></tr>"""]
    for cc in sorted(by_cc):
        p.append(f"<tr><td>{e(cc)}</td><td class=n>{len(by_cc[cc][0])}</td><td class=n>{by_cc[cc][1]}</td></tr>")
    p.append("</table>")
    p.append(f"<h2>Same product, different price</h2><p class=muted>{len(gs)} products are sold in 2 or more shops. "
             f"Largest gaps first.</p>")
    if gs:
        p.append("<table><tr><th>Product</th><th class=n>Shops</th><th>Cheapest</th><th>Dearest</th><th class=n>Gap</th></tr>")
        for g in gs[:TOP_GAPS]:
            p.append(f"<tr><td>{e(g['product'])}</td><td class=n>{g['shops']}</td>"
                     f"<td>€{g['low']:.2f} · {e(g['low_shop'])} ({e(g['low_cc'])})</td>"
                     f"<td>€{g['high']:.2f} · {e(g['high_shop'])} ({e(g['high_cc'])})</td>"
                     f"<td class=n>{g['gap_pct']:.0f}%</td></tr>")
        p.append("</table>")
    p.append("<h2>Price level by country</h2>")
    if levels:
        p.append("<p class=muted>The same products compared across countries: 0% is the median, +10% means 10% dearer.</p>"
                 "<table><tr><th>Country</th><th class=n>Level</th><th class=n>Products compared</th></tr>")
        for cc, v in sorted(levels.items(), key=lambda x: x[1]["index_pct"]):
            p.append(f"<tr><td>{e(cc)}</td><td class=n>{v['index_pct']:+.1f}%</td><td class=n>{v['products']}</td></tr>")
        p.append("</table>")
    else:
        p.append("<p class=muted>Not enough of the same products in several countries yet.</p>")
    p.append("<h2>Discounting</h2>")
    if disc:
        p.append(f"<p>{len(disc)} of {len(offs)} offers ({len(disc) / len(offs) * 100:.0f}%) show a crossed-out old price; "
                 f"median discount {st.median(depth) * 100:.0f}%.</p>")
    else:
        p.append("<p>No offers show a crossed-out old price.</p>")
    p.append("<h2>Changes since last week</h2>")
    if chg is None:
        p.append("<p class=muted>From the second weekly report on.</p>")
    else:
        p.append(f"<p>Prices up: {chg['up']} · down: {chg['down']} · new offers: {chg['new']} · gone: {chg['gone']}.</p>")
        if chg["top"]:
            p.append("<table><tr><th>Shop</th><th>Product</th><th class=n>Was</th><th class=n>Now</th></tr>")
            for d, (s, prod, size), a, b in chg["top"]:
                p.append(f"<tr><td>{e(s)}</td><td>{e(prod)} {e(size)}</td><td class=n>€{a:.2f}</td><td class=n>€{b:.2f}</td></tr>")
            p.append("</table>")
    p.append("<p class=muted>Every offer is in the attached table offers.csv. Only prices any visitor can see are read; "
             "pricing decisions stay with you. Questions: partners@eupriceindex.com</p></body></html>")
    return "".join(p)


def build(brand, pairs, prev=None, countries=None, day=None):
    day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows = brand_rows(P.load(pairs), brand)
    if countries:
        rows = [r for r in rows if r[2] in countries]
    offs = offers(rows, day)
    gs = gaps(rows)
    levels = country_levels(gs)
    chg = changes(offs, prev)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(offs[0].keys()) if offs else
                       ["shop", "country", "product", "size", "barcode", "price_eur", "old_price_eur", "in_stock", "checked"])
    w.writeheader()
    w.writerows(offs)
    summary = {"offers": len(offs), "shops": len({o["shop"] for o in offs}), "products_compared": len(gs)}
    return render(brand, day, rows, offs, gs, levels, chg), buf.getvalue(), summary


def main(argv):
    out, brand, rest = argv[0], argv[1], argv[2:]
    prev = countries = None
    pairs = []
    i = 0
    while i < len(rest):
        if rest[i] == "--prev":
            prev, i = rest[i + 1], i + 2
        elif rest[i] == "--countries":
            countries, i = {c.strip().upper() for c in rest[i + 1].split(",") if c.strip()}, i + 2
        else:
            pairs.append(rest[i]); i += 1
    page, table, summary = build(brand, pairs, prev, countries)
    os.makedirs(out, exist_ok=True)
    open(os.path.join(out, "report.html"), "w", encoding="utf-8").write(page)
    open(os.path.join(out, "offers.csv"), "w", encoding="utf-8", newline="").write(table)
    print(json.dumps(summary))


if __name__ == "__main__":
    main(sys.argv[1:])
