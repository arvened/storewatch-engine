"""Offers of ONE brand from the niche databases, for the paid report and the price alerts (independent check 24.12.2026).

  brand      "Montale", "Montale Paris" and a title "Montale ..." in a shop without a brand field are one brand;
             "inspired by Montale" is not
  kind       tester / sample also when only the shop's address or tags say so
  product()  perfume: same size and the same name words = one product; Delina, Delina Exclusif and Delina La Rosée
             are three. A title with unknown extra words is left alone: a missed match is better than a wrong one
"""
import os, re, sqlite3, sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brandmatch as B
import pet_index as P

GENERIC_BRAND = {"paris", "parfum", "parfums", "perfume", "perfumes", "profumo", "profumi", "fragrance", "fragrances",
                 "cosmetics", "official", "eau", "de", "edp", "edt", "toilette"}
KEEP = {"de"}                                              # part of a name ("de marly"), generic only on its own
DUPE = re.compile(r"\b(ricorda|ricordano|richiam\w*|remind\w*|reminiscent|rappel\w*|erinner\w*|recuerd\w*|przypomina\w*|aminteste\w*"
                  r"|in stile|estilo|na wzor|inspir\w*|ispirat\w*|dupes?|duftzwilling\w*|clone|simil[ei]|equivalen\w*|zamiennik\w*|odpowiednik\w*"
                  r"|alternativ\w* (?:to|zu|a|voor)|type of|smells like|riecht wie)\b")
TESTER = re.compile(r"\b(tester\w*|unboxed|no box|without box|ohne (?:ovp|box|verpackung|karton)|sans (?:boite|emballage)"
                    r"|senza (?:scatola|confezione)|sin caja|zonder doos(?:je)?|bez (?:pudelka|opakow\w*|krabicky|krabice|kartonika)"
                    r"|fara cutie)\b|без опаковк")
SAMPLE = re.compile(r"\b(samples?|minta|probe|proben|abfullung\w*|decants?|muestras?|echantillons?|campion\w*|probka|probki"
                    r"|vzork\w*|vzorek|mostra|monster|staaltje|proov|mostre|provrør)\b")
TLD = {"bg": "BG", "hr": "HR", "si": "SI", "ee": "EE", "lv": "LV", "lt": "LT", "mt": "MT", "cy": "CY"}


BOXED = re.compile(r"\b(scatolat\w*|boxed|with box|in box|con scatola|sealed)\b")


def plain(t):
    return B.unaccent((t or "").lower()).replace("ł", "l").replace("ß", "ss")


def core(brand):
    """'montale paris' -> 'montale', 'parfums de marly' -> 'de marly', 'paris' -> 'paris'."""
    ws = brand.split()
    out = [w for w in ws if w not in GENERIC_BRAND or w in KEEP]
    return " ".join(out) if any(w not in KEEP for w in out) else brand


def nameless(v, url):
    """The brand field says nothing: empty, only general words, or the shop's own name."""
    if v in B.SKIP_BRAND or len(v) < 2 or all(w in GENERIC_BRAND for w in v.split()):
        return True
    host = re.sub(r"[^a-z0-9]", "", P.stem(url))
    own = v.replace(" ", "").replace("&", "")
    return len(host) >= 5 and len(own) >= 5 and (own.startswith(host) or host.startswith(own))


def small(text):
    """Perfume of 10 ml or less: a sample or a decant filled by the shop."""
    ml = [x for x in B.parse(text, "")[0] if x.endswith("ml")]              # "2 ml 0.06 oz" is 2 ml
    return bool(ml) and all("x" not in x and float(x[:-2]) <= 10 for x in ml)


def mark(text, handle, tags, perfume):
    if SAMPLE.search(text) or perfume and small(text):
        return "sample"
    if TESTER.search(text):
        return "tester"
    # the address or a tag may know better; when the shop contradicts itself, the offer is not compared
    if not (TESTER.search(handle) or re.search(r"\btester", tags)):
        return ""
    return "unclear" if BOXED.search(text) or BOXED.search(tags) else "tester"


def country(url, market):
    cc = B.country(url, market)
    return TLD.get(url.rstrip("/").rsplit(".", 1)[-1].lower(), cc) if cc == "EU" else cc


def latest(con, market):
    """[(shop url, platform, snapshot id, day read)] of active shops."""
    stores = dict(con.execute("select url, platform from stores where active=1 and market=?", (market,)))
    last = {}
    for sid, url, at in con.execute("select id, store_url, taken_at from snapshots where status='ok' and taken_at >= ? "
                                    "order by taken_at", (B.fresh_since(),)):
        if url in stores:
            last[url] = (sid, at[:10])
    return [(u, stores[u], *v) for u, v in last.items()]


def variants(con, sid, url, brand):
    """The brand's products in one snapshot: dicts, in and out of stock."""
    want = core(B.norm_brand(brand))
    if not want:
        return
    seen = {}
    perfume = con.execute("select market from stores where url=?", (url,)).fetchone()[0] == "perfume"
    for vid, title, vt, vendor, handle, tags, price, comp, avail, gtin in con.execute(
            "select variant_id, product_title, variant_title, vendor, handle, tags, price, compare_at_price, available, gtin "
            "from variants where snapshot_id=?", (sid,)):
        v = (vendor or "").strip()
        if v not in seen:
            seen[v] = core(B.norm_brand(P.clean_vendor(v, "")))
        b = seen[v]
        if b and v.lower() == (title or "").strip().lower():
            b = ""                                                  # the shop put the whole title in the brand field
        if b != want:
            own = re.sub(r"[^a-z0-9]", "", P.stem(url))             # "ShopName 448 ... Haltane": the shop's own copy
            if len(own) >= 5 and re.sub(r"[^a-z0-9]", "", plain(title)).startswith(own):
                continue
            if not nameless(b, url) or f" {want} " not in " " + " ".join(re.findall(r"[a-z0-9]+", plain(title))) + " ":
                continue
        full = f"{title or ''} {'' if (vt or '').lower() in ('default title', 'default') else vt or ''}".strip()
        full = re.sub(r"^\s*ProductGroup\s+\d+\s*", "", full)
        text = plain(full)
        if not price or price <= 0 or P.junk_title(full) or not (full or gtin) or DUPE.search(text):
            continue
        comp = comp or 0
        yield {"id": vid, "title": full, "handle": handle or "", "price": float(price),
               "old": comp if price < comp <= 5 * price else 0,     # 104 "instead of" 13500 is a shop's typing error
               "in_stock": bool(avail), "gtin": (gtin or "").strip(),
               "mark": mark(text, plain((handle or "").replace("-", " ")), plain(tags), perfume)}


def row(brand, url, cc, v, rate=1):
    """The 10 fields the matching code works with; the mark travels among the words."""
    s, n, tk = B.parse(v["title"], B.norm_brand(brand) + " paris")
    if v["mark"]:
        tk = tk | {v["mark"]}
    return (B.norm_brand(brand), url, cc, v["gtin"], s, n, tk, v["price"] / rate, v["old"] / rate, v["title"][:90])


def rate_of(cc):
    """Units of the country's currency per euro; None = no ECB rate, the country is left out."""
    return P.RATES.get(P.CURRENCY[cc]) if cc in P.CURRENCY else 1


def load(pairs, brand):
    """In-stock offers of the brand -> (rows, {shop url: day read})."""
    rows, days = [], {}
    for pair in pairs:
        db, market = pair.rsplit(":", 1)
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        for url, _, sid, day in latest(con, market):
            cc = country(url, market)
            rate = rate_of(cc)
            if not rate:
                continue
            for v in variants(con, sid, url, brand):
                if v["in_stock"]:
                    rows.append(row(brand, url, cc, v, rate))
                    days[url] = day
        con.close()
    return rows, days


# ---------- the same perfume in different shops ----------
NOISE = set("""edp eau water parfum parfums perfume perfumes profumo profumi parfem parfemovana parfemova perfumowana apa agua apă
spray vapo vaporisateur vaporizzatore natural naturel unisex unisexe uni uomo donna uomini homme femme hommes femmes men women man woman
mens womens him her pour per lui lei herren damen heren dames mannen vrouwen barbati femei dama barbat panska damska pansky damsky
paris geur duft fragrance fragranza scent scatolato scatola boxed new nou original originale authentic formato capacita pojemnosc
contenance inhalt volume size ml niche nicchia novita gr""".split())
SAME = {"exklusif": "exclusif", "exclusive": "exclusif", "esclusif": "exclusif", "absolue": "absolu", "roses": "rose",
        "intens": "intense", "intenso": "intense", "musks": "musk", "fruity": "fruity", "lotion": "lotion",
        "kerze": "candle", "candela": "candle", "bougie": "candle", "kaars": "candle"}
DIFFERENT = {"exclusif", "rosee", "intense", "extrait", "edt", "elixir", "absolu", "sport", "tester", "sample", "unclear", "body", "hair",
             "cream", "candle", "set", "refill", "coffret", "gift"}


MEN = set("uomo homme hommes men man mens him herren heren mannen barbati barbat panska pansky meski meska masculino hombre".split())
WOMEN = set("donna femme femmes women woman womens her damen dames vrouwen femei dama damska damsky damske mujer lei".split())
NOISE |= MEN | WOMEN


def by_sex(group):
    """'Journey Man' and 'Journey Woman' are two products; then a title that says neither belongs to neither."""
    men = [r for r in group if r[6] & MEN and not r[6] & WOMEN]
    women = [r for r in group if r[6] & WOMEN and not r[6] & MEN]
    return [men, women] if men and women else [group]


def words(r):
    return frozenset(SAME.get(w, w) for w in r[6]) - NOISE


def perfume_parts(rows):
    """Groups of the same product. Rows without a size are left out unless a barcode places them."""
    groups = defaultdict(list)
    for r in rows:
        if words(r) and (r[4] or r[3]):
            groups[(r[4], r[5], words(r))].append(r)
    parent = {k: k for k in groups}

    def find(k):
        while parent[k] != k:
            k = parent[k]
        return k
    by_code = defaultdict(set)                                       # one barcode, same size: other spelling, same product
    for k, rs in groups.items():
        for r in rs:
            if len(r[3]) >= 8 and not r[3].startswith("2"):
                by_code[r[3]].add(k)
    for ks in by_code.values():
        ks = sorted(ks, key=str)
        for a in ks:
            for b in ks:
                if (a[0] == b[0] or not a[0] or not b[0]) and a[2] & DIFFERENT == b[2] & DIFFERENT and a[2] & b[2]:
                    ra, rb = find(a), find(b)
                    if ra != rb and (ra[0] == rb[0] or not ra[0] or not rb[0]):
                        parent[max(ra, rb, key=lambda k: (not k[0], str(k)))] = min(ra, rb, key=lambda k: (not k[0], str(k)))
    out = defaultdict(list)
    for k, rs in groups.items():
        if k[0] or find(k) != k:
            out[find(k)] += rs
    return [p for g in out.values() for p in by_sex(g)]


def same_products(rows, perfume):
    if perfume:
        yield from perfume_parts(rows)
    else:
        for cl in B.cluster(rows):
            yield from P.refine(cl)
