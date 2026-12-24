"""Weekly report for ONE paying brand (paid product: shop names are shown — decision 13.12.2026).

Usage:
  RATES='{"PLN":4.25,...}' python3 brand_report.py OUT_DIR "Brand name" [--prev PREV_OFFERS.csv] [--countries DE,FR] \
      db:market [db:market ...]
Writes OUT_DIR/report.html (opens on a phone, no scripts, no outside links) and OUT_DIR/offers.csv,
prints a one-line JSON summary (counts only) to stdout.

Report parts (as promised on eupriceindex.com/brands/):
  coverage (shops, countries, offers) · same product, different price (largest gaps) ·
  price level by country · discounting · changes since last week (when PREV_OFFERS.csv is given).

Fair comparison (decision 24.12.2026): testers / unboxed items and samples are never compared with the regular
product; a shop in a non-euro country that shows euros is not converted twice; an offer below half or above twice
the usual price of the product is not counted as a gap, it is listed under "Unusual prices" to be checked by hand.
"""
import csv, html, io, json, os, re, statistics as st, sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brand_data as D
import brandmatch as B
import pet_index as P

TOP_GAPS = 25
ODD_LOW, ODD_HIGH = 0.5, 2.0      # share of the product's median price; outside = "unusual", not a gap
SAMPLE_ML = 5                     # a perfume of 5 ml or less is a sample
MIN_EURO_PRODUCTS = 3             # products needed to tell that a shop shows euros


def kind(r):
    """'sample', 'tester', 'regular', or 'unclear' (boxed in the title, tester in the page address)."""
    title = D.plain(r[9])
    if "sample" in r[6] or D.SAMPLE.search(title) or r[4] and all(
            re.fullmatch(r"[\d.]+ml", x) and float(x[:-2]) <= SAMPLE_ML for x in r[4]):
        return "sample"
    if "tester" in r[6] or D.TESTER.search(title):
        return "tester"
    return "unclear" if "unclear" in r[6] else "regular"


def parts(rows, perfume=False):
    """Groups of the same product, each of one kind."""
    for k in ("regular", "tester", "sample"):
        for p in D.same_products([r for r in rows if kind(r) == k], perfume):
            yield k, p


def euro_shops(rows, perfume=False, others=None):
    """Shops in non-euro countries whose prices were already euros: converted, they sit 1/rate below everyone else.
    Very cheap goods of ONE brand look the same, so the shop's other brands decide: others(urls) gives their rows."""
    ratio = defaultdict(list)
    for _, part in parts(rows, perfume):
        euro = [r[7] for r in part if r[2] not in P.CURRENCY]
        if euro:
            for r in part:
                if r[2] in P.CURRENCY:
                    ratio[(r[1], r[2])].append(r[7] / st.median(euro))
    out = {}
    for (u, cc), v in ratio.items():
        rate = P.RATES.get(P.CURRENCY[cc], 1)
        if len(v) >= MIN_EURO_PRODUCTS and rate > 2 and st.median(v) < 1.8 / rate:
            out[u] = rate
    if out and others:
        out = {u: r for u, r in out.items() if u in euro_shops(others({u}))}
    return out


def other_brands(pairs, brand):
    """Rows of the other brands a suspect shop sells (up to 40 brands), from all shops."""
    cache = []

    def get(urls):
        if not cache:
            cache.append(P.load(pairs))
        want = D.core(B.norm_brand(brand))
        n = Counter(r[0] for r in cache[0] if r[1] in urls and D.core(r[0]) != want)
        top = {b for b, _ in n.most_common(40)}
        return [r for r in cache[0] if r[0] in top]
    return get


def fix_euro(rows, perfume=False, others=None):
    fix = euro_shops(rows, perfume, others)
    return [(*r[:7], r[7] * fix[r[1]], (r[8] or 0) * fix[r[1]], *r[9:]) if r[1] in fix else r for r in rows]


def shop(url):
    h = (urlparse(url if "//" in url else "//" + url).hostname or url).lower()
    return h[4:] if h.startswith("www.") else h


def offers(rows, day, days=None):
    """One line per offer, sorted, for offers.csv and the week-on-week comparison."""
    out = []
    for b, url, cc, gtin, sz, n, tk, price, comp, title in rows:
        out.append({"shop": shop(url), "country": cc, "product": title, "size": P.human_size(sz),
                    "barcode": gtin, "price_eur": f"{price:.2f}",
                    "old_price_eur": f"{comp:.2f}" if comp and comp > price else "",
                    "in_stock": "yes", "checked": (days or {}).get(url, day), "type": kind((b, url, cc, gtin, sz, n, tk, price, comp, title))})
    out.sort(key=lambda o: (o["product"].lower(), o["country"], o["shop"]))
    return out


def name(r):
    """Product name for the report, without leftovers of the shop's own size field."""
    t = re.sub(r"\s*(?:Размер|Вид|Formato|Capacit[àa]|Pojemność|Size)\s*:.*$", "", r[9], flags=re.I)
    size = P.human_size(r[4])
    lab = P.label(t, "").rstrip(" ,(-–|")
    return f"{lab}, {size}" if size else lab


def gaps(rows, perfume=False):
    """Same regular product in 2+ shops: cheapest vs dearest. Returns (gaps, unusual offers).
    A shop where at least half of 5+ compared products are unusual is unusual as a whole."""
    res, odd = compare(rows, perfume)
    n = Counter(shop(o[0][1]) for o in odd)
    good = Counter(s for g in res for s in {shop(r[1]) for r in g["rows"]})
    strange = {s for s, k in n.items() if k + good[s] >= 5 and k >= good[s]}
    return compare(rows, perfume, strange) if strange else (res, odd)


def compare(rows, perfume, strange=frozenset()):
    res, odd = [], []
    for k, part in parts(rows, perfume):
        if k != "regular":
            continue
        by_shop = {}
        for r in part:
            s = shop(r[1])
            if s not in by_shop or r[7] < by_shop[s][7]:
                by_shop[s] = r
        if len(by_shop) < 2:
            continue
        apart = {s: r for s, r in by_shop.items() if s in strange}
        by_shop = {s: r for s, r in by_shop.items() if s not in strange}
        if apart:
            usual = st.median(r[7] for r in by_shop.values()) if len(by_shop) >= 2 else None
            odd += [(r, usual) for r in apart.values()]
        if len(by_shop) < 2:
            continue
        med = st.median(r[7] for r in by_shop.values())
        lo, hi = (f(r[7] for r in by_shop.values()) for f in (min, max))
        if len(by_shop) == 2 and hi / lo > ODD_HIGH:      # two shops, very far apart: no way to tell which is right
            odd += [(r, None) for r in by_shop.values()]
            continue
        bad = {s for s, r in by_shop.items() if not ODD_LOW <= r[7] / med <= ODD_HIGH}
        odd += [(by_shop[s], med) for s in bad]
        good = {s: r for s, r in by_shop.items() if s not in bad}
        if len(good) < 2:
            continue
        lo = min(good.values(), key=lambda r: r[7])
        hi = max(good.values(), key=lambda r: r[7])
        res.append({"product": name(lo), "shops": len(good),
                    "low": lo[7], "low_shop": shop(lo[1]), "low_cc": lo[2],
                    "high": hi[7], "high_shop": shop(hi[1]), "high_cc": hi[2],
                    "gap_pct": (hi[7] / lo[7] - 1) * 100,
                    "rows": [r for r in part if shop(r[1]) in good and ODD_LOW <= r[7] / med <= ODD_HIGH]})
    res.sort(key=lambda g: g["gap_pct"], reverse=True)
    odd.sort(key=lambda o: (name(o[0]).lower(), o[0][7]))
    return res, odd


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


def render(brand, day, rows, offs, gs, levels, chg, odd=()):
    e = html.escape
    samples = sum(o["type"] == "sample" for o in offs)
    offs = [o for o in offs if o["type"] != "sample"]          # sample sellers are not the brand's market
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
    if samples:
        p.append(f"<p class=muted>Not counted: {samples} offers of samples and small fillings (in the table only).</p>")
    lost = sum(o["type"] == "regular" and not o["size"] and not o["barcode"] for o in offs)
    unsized = f" {lost} offers name no size on the shop's page, so they cannot be compared either." if lost else ""
    p.append(f"<h2>Same product, different price</h2><p class=muted>{len(gs)} products are sold in 2 or more shops. "
             f"Largest gaps first. Testers, unboxed items and samples are not compared.{unsized}</p>")
    if gs:
        p.append("<table><tr><th>Product</th><th class=n>Shops</th><th>Cheapest</th><th>Dearest</th><th class=n>Gap</th></tr>")
        for g in gs[:TOP_GAPS]:
            p.append(f"<tr><td>{e(g['product'])}</td><td class=n>{g['shops']}</td>"
                     f"<td>€{g['low']:.2f} · {e(g['low_shop'])} ({e(g['low_cc'])})</td>"
                     f"<td>€{g['high']:.2f} · {e(g['high_shop'])} ({e(g['high_cc'])})</td>"
                     f"<td class=n>{g['gap_pct']:.0f}%</td></tr>")
        p.append("</table>")
    if odd:
        p.append("<h2>Unusual prices</h2><p class=muted>Below half or above twice the usual price of the same product, or "
                 "two shops too far apart, or a shop where most prices are like that. Often a wrong size or a mistake in the shop. Not counted in this report: "
                 "please open the shop's page before acting.</p>"
                 "<table><tr><th>Product</th><th>Shop</th><th class=n>Price</th><th class=n>Usual price</th></tr>")
        for o, med in odd[:TOP_GAPS]:
            p.append(f"<tr><td>{e(name(o))}</td><td>{e(shop(o[1]))} ({e(o[2])})</td><td class=n>€{o[7]:.2f}</td>"
                     f"<td class=n>{f'€{med:.2f}' if med else 'not clear'}</td></tr>")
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
    perfume = any(p.rsplit(":", 1)[1] == "perfume" for p in pairs)
    rows, days = D.load(pairs, brand)
    rows = fix_euro(rows, perfume, other_brands(pairs, brand))
    if countries:
        rows = [r for r in rows if r[2] in countries]
    offs = offers(rows, day, days)
    gs, odd = gaps(rows, perfume)
    levels = country_levels(gs)
    chg = changes(offs, prev)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(offs[0].keys()) if offs else
                       ["shop", "country", "product", "size", "barcode", "price_eur", "old_price_eur", "in_stock", "checked", "type"])
    w.writeheader()
    w.writerows(offs)
    main_ = [o for o in offs if o["type"] != "sample"]
    summary = {"offers": len(main_), "shops": len({o["shop"] for o in main_}), "samples": len(offs) - len(main_), "products_compared": len(gs), "unusual": len(odd)}
    return render(brand, day, rows, offs, gs, levels, chg, odd), buf.getvalue(), summary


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
