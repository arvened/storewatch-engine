"""Public pet-food price index: the SAME product, priced by country (aggregates only).

Usage: python3 pet_index.py OUT_DIR db:market [db:market ...]
Writes OUT_DIR/index.json (+ index.html when tools/pet_index_page.html exists next to this file).

Method (published on the page):
  * latest successful snapshot of every active shop, in-stock offers only, EUR shops only;
  * products matched across shops by brandmatch (barcode, then size + words in 8 languages);
  * a product counts when it is sold in 2+ of the countries shown;
  * product price in a country = median of the shops' lowest price there;
  * country index = median, over its products, of (country price / median of all country prices) - 1;
  * a country row is published only with >= MIN_SHOPS shops that have matched products (rule: 5);
  * no shop names, no single-shop prices, no product prices.
"""
import json, os, statistics as st, sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brandmatch as B

COUNTRIES = {"DE": "Germany", "FR": "France", "IT": "Italy", "ES": "Spain"}
MIN_SHOPS = int(os.environ.get("MIN_SHOPS", "5"))
MIN_PRODUCTS = 10
NAMES = {"hill s": "Hill's", "hills": "Hill's", "royal canin": "Royal Canin", "purina pro plan": "Purina Pro Plan"}          # brand/segment cell needs this many products in the country
CAT = {"cat", "katze", "katzen", "chat", "chats", "gatto", "gatti", "gato", "gatos", "kitten", "chaton", "gattino"}
DOG = {"dog", "hund", "hunde", "chien", "chiens", "cane", "cani", "perro", "perros", "puppy", "chiot", "cucciolo",
       "cachorro", "welpe", "welpen"}
WET = {"nassfutter", "humide", "umido", "humedo", "humeda", "pate", "patee", "mousse", "sachet", "sachets", "beutel",
       "dose", "dosen", "lattina", "lata", "latas", "bustina", "bustine", "terrine", "gravy", "jelly", "gelee", "sauce",
       "salsa", "frischebeutel", "pouch", "pouches", "boite", "boites", "schale"}
DRY = {"trockenfutter", "croquettes", "crocchette", "secco", "pienso", "kibble", "dry", "trocken", "croccantini"}


def segment(title):
    w = set(B.re.findall(r"[a-z]+", B.unaccent(title.lower())))
    animal = "cat" if w & CAT and not w & DOG else "dog" if w & DOG and not w & CAT else None
    kind = "wet" if w & WET and not w & DRY else "dry" if w & DRY and not w & WET else None
    return animal, kind


JUNK_TITLES = {"inicio", "home", "accueil", "startseite", "start", "home page"}


def junk_title(t):
    return (t or "").strip().lower() in JUNK_TITLES


def clean_vendor(vendor, title):
    """The generic reader sometimes stores a URL, a label or the whole title in the brand field."""
    v = (vendor or "").strip()
    if "#brand-" in v:
        return v.split("#brand-", 1)[1].replace("-", " ")
    if v.startswith("http"):
        slug = v.rstrip("/").rsplit("/", 1)[-1]
        return slug.replace("-", " ") if slug and len(slug) <= 30 else ""
    if v.lower() in ("codigo ean", "ean", "gtin", "brand", "marca", "marque", "marke") or len(v) > 40 \
            or (title and v.lower() == title.strip().lower()):
        return ""
    return v


def load(pairs):
    """brandmatch.load + brand taken from the title for shops that publish no brand field."""
    raw = []   # (vendor_norm, url, cc, gtin, title, price, compare)
    for pair in pairs:
        db, market = pair.split(":")
        c = B.sqlite3.connect(db)
        stores = {u for (u,) in c.execute("select url from stores where active=1 and market=?", (market,))}
        latest = {}
        for sid, url in c.execute("select id, store_url from snapshots where status='ok' order by taken_at"):
            if url in stores:
                latest[url] = sid
        for url, sid in latest.items():
            cc = B.country(url, market)
            for title, vt, vendor, price, comp, avail, gtin in c.execute(
                    "select product_title, variant_title, vendor, price, compare_at_price, available, gtin "
                    "from variants where snapshot_id=?", (sid,)):
                if not price or price <= 0 or not avail:
                    continue
                full = f"{title or ''} {'' if (vt or '').lower() in ('default title', 'default') else vt or ''}".strip()
                raw.append((B.norm_brand(clean_vendor(vendor, title)), url, cc, (gtin or "").strip(),
                            "" if junk_title(full) else full, float(price), comp or 0))
    known = Counter(r[0] for r in raw if r[0] not in B.SKIP_BRAND and len(r[0]) >= 3)
    known = sorted((b for b, n in known.items() if n >= 5), key=len, reverse=True)
    rows = []
    for b, url, cc, gtin, full, price, comp in raw:
        if b in B.SKIP_BRAND or len(b) < 2:
            t = " " + " ".join(B.re.findall(r"[a-z0-9]+", B.unaccent(full.lower()))) + " "
            b = next((k for k in known if f" {k} " in t), "")
            if not b:
                continue
        if not full and not gtin:
            continue
        s, n, tk = B.parse(full, b)
        rows.append((b, url, cc, gtin, s, n, tk, price, comp, full[:90]))
    return rows


def human_size(sz):
    out = []
    for t in sz:
        m = B.re.match(r"(?:(\d+)x)?([\d.]+)g$", t)
        if not m:
            return ""
        n, g = m.group(1), float(m.group(2))
        w = f"{g / 1000:g} kg" if g >= 1000 else f"{g:g} g"
        out.append(f"{n} × {w}" if n else w)
    return " + ".join(out)


def label(title, size):
    t = B.re.sub(r"\s+", " ", title).strip()
    t = B.re.sub(r"\s*[-–]?\s*(\d+\s*[x×]\s*)?\d+([,.]\d+)?\s*(kg|g|gr)\b.*$", "", t, flags=B.re.I)
    t = t[:48].rstrip(" -–,") + ("…" if len(t) > 48 else "")
    return f"{t}, {size}" if size else t


def refine(cl):
    """Split a cluster so that each part has one barcode at most and one pack size.
    Rows: (brand, url, cc, gtin, sizes, nums, tokens, price, compare, title)."""
    parts = defaultdict(list)
    loose = []
    for r in cl:
        (parts[("g", r[3])] if r[3] else loose).append(r)
    size_of = {}
    for k, rs in parts.items():
        sz = Counter(r[4] for r in rs if r[4]).most_common(1)
        size_of[k] = sz[0][0] if sz else None
    for r in loose:
        if not r[4]:
            continue                       # no barcode and no size: cannot be placed safely
        hits = [k for k, sz in size_of.items() if sz == r[4]]
        parts[hits[0] if len(hits) == 1 else ("s", r[4])].append(r)
    out = []
    for k, rs in parts.items():
        sz = size_of.get(k) or (k[1] if k[0] == "s" else None)
        rs = [r for r in rs if not r[4] or not sz or r[4] == sz]   # drop rows with another pack size
        if sz is None and k[0] == "g":
            rs = [r for r in rs if r[3]]                           # barcode-only group
        if rs:
            out.append(rs)
    return out


def load_rows(pairs):
    rows = [r for r in load(pairs) if r[2] in COUNTRIES]
    # a barcode used for several pack sizes in one shop is a parent code, not a product code
    sizes = defaultdict(set)
    for r in rows:
        if r[3] and r[4]:
            sizes[(r[1], r[3])].add(r[4])
    bad = {k[1] for k, v in sizes.items() if len(v) > 1}
    return [r if r[3] not in bad else (r[0], r[1], r[2], "", *r[4:]) for r in rows]


def build(pairs):
    rows = load_rows(pairs)
    clusters = [p for cl in B.cluster(rows) for p in refine(cl)]
    shops_total = defaultdict(set)
    for r in rows:
        shops_total[r[2]].add(r[1])
    disc = defaultdict(lambda: [0, 0])
    for r in rows:
        disc[r[2]][1] += 1
        if r[8] and r[8] > r[7]:
            disc[r[2]][0] += 1

    products = []   # (brand, animal, kind, {cc: price}, {cc: set(shops)})
    for cl in clusters:
        best = defaultdict(dict)
        for r in cl:
            best[r[2]][r[1]] = min(r[7], best[r[2]].get(r[1], 1e12))
        if len(best) < 2:
            continue
        if not any(r[4] and all(x.endswith("g") for x in r[4]) for r in cl):
            continue                       # food only: pack size in g/kg (drops beds, toys, aquarium liquids)
        price = {cc: st.median(v.values()) for cc, v in best.items()}
        if max(price.values()) / min(price.values()) >= 3:     # almost surely a size mismatch
            continue
        names = [r[9] for r in cl if r[9]]
        if not names:
            continue
        title = Counter(names).most_common(1)[0][0]
        a, k = segment(" ".join(r[9] for r in cl))
        sz = Counter(r[4] for r in cl if r[4]).most_common(1)
        products.append((cl[0][0], a, k, price, {cc: set(v) for cc, v in best.items()}, title,
                         human_size(sz[0][0]) if sz else ""))

    def index(prods):
        rel = defaultdict(list)
        shops = defaultdict(set)
        for p in prods:
            m = st.median(p[3].values())
            for cc, v in p[3].items():
                rel[cc].append(v / m - 1)
                shops[cc] |= p[4][cc]
        return {cc: {"index_pct": round(st.median(v) * 100, 1), "products": len(v), "shops": len(shops[cc])}
                for cc, v in rel.items()}

    publish = {cc for cc, v in index(products).items() if v["shops"] >= MIN_SHOPS}
    # the level of a country is measured only against the countries actually shown
    kept = []
    for p in products:
        pr = {cc: v for cc, v in p[3].items() if cc in publish}
        if len(pr) >= 2:
            kept.append((p[0], p[1], p[2], pr, {cc: p[4][cc] for cc in pr}, p[5], p[6]))
    collected = index(products)
    products = kept
    overall = index(products)
    publish = {cc for cc in publish if overall.get(cc, {}).get("shops", 0) >= MIN_SHOPS}

    def cells(prods, min_shops=1):
        out = {}
        for cc, v in index(prods).items():
            if cc in publish and v["products"] >= MIN_PRODUCTS and v["shops"] >= min_shops:
                out[cc] = {"index_pct": v["index_pct"], "products": v["products"]}
        return out

    segs = []
    for a in ("dog", "cat"):
        for k in ("dry", "wet"):
            c = cells([p for p in products if p[1] == a and p[2] == k])
            if c:
                segs.append({"animal": a, "kind": k, "countries": c})
    by_brand = defaultdict(list)
    for p in products:
        by_brand[p[0]].append(p)
    brands = []
    for b, ps in by_brand.items():
        c = cells(ps, min_shops=2)        # 2+ shops per country: not one retailer's own label
        if len(c) >= 2:
            brands.append({"brand": NAMES.get(b, b.title()), "products": len(ps), "countries": c})
    brands.sort(key=lambda x: -x["products"])

    # example: one well-known product in all published countries (helps the reader; brand + size only)
    examples = []
    pool = [p for p in products if sum(1 for cc in p[3] if cc in publish and len(p[4][cc]) >= 2) >= 2]
    pool.sort(key=lambda p: (-len(set(p[3]) & publish), -sum(len(s) for s in p[4].values())))
    seen = set()
    for p in pool:
        if p[0] in seen and len(examples) < 4:
            continue                      # one example per brand first
        seen.add(p[0])
        examples.append({"product": label(p[5], p[6]), "brand": NAMES.get(p[0], p[0].title()),
                         "price_eur": {cc: round(p[3][cc], 2) for cc in sorted(publish) if cc in p[3]}})
        if len(examples) >= 6:
            break

    countries = []
    for cc in COUNTRIES:
        v = overall.get(cc)
        countries.append({
            "code": cc, "name": COUNTRIES[cc],
            "published": cc in publish,
            "shops_collected": len(shops_total.get(cc, ())),
            "index_pct": v["index_pct"] if v and cc in publish else None,
            "products": v["products"] if v and cc in publish else collected.get(cc, {}).get("products", 0),
            "shops_matched": collected.get(cc, {}).get("shops", 0),
            "discount_share_pct": round(disc[cc][0] / disc[cc][1] * 100) if disc[cc][1] and cc in publish else None,
        })
    return {
        "niche": "petfood",
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "min_shops": MIN_SHOPS,
        "matched_products": len(products),
        "countries": countries,
        "segments": segs,
        "brands": brands[:15],
        "examples": examples,
    }


def main():
    out, pairs = sys.argv[1], sys.argv[2:]
    os.makedirs(out, exist_ok=True)
    data = build(pairs)
    with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    page = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pet_index_page.html")
    if os.path.exists(page):
        with open(page, encoding="utf-8") as f:
            html = f.read().replace("/*DATA*/null", json.dumps(data, ensure_ascii=False))
        with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
            f.write(html)
    print(json.dumps({k: data[k] for k in ("matched_products", "countries")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
