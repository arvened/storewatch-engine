"""Brand scan v2: same-product matching across shops and niches.

Usage: python3 brandmatch.py OUT.json db:market [db:market ...]
Matching per brand:
  1. GTIN (barcode) when the shop publishes it;
  2. otherwise normalized title: accents removed, brand words removed, stop words in 8 languages removed,
     sizes made canonical (200 ml / 0,2 l -> 200ml; 1,5 kg -> 1500g; 60 Kapseln -> 60pcs),
     then products of one brand with the SAME size and the SAME other numbers are merged when their
     word sets overlap by >= 0.75 (Jaccard).
Prices are compared only in EUR shops together; PLN, CZK, SEK, DKK, HUF, RON shops only inside their country.
"""
import datetime, json, os, re, sqlite3, sys, unicodedata
from collections import defaultdict
from urllib.parse import urlparse


def fresh_since():
    """Freshness gate (Eduard's gate checklist «Все пять», 23.12.2026): with MAX_AGE_DAYS=N a shop whose newest
    good snapshot is older than N days is left out of the public pages instead of showing old prices.
    Not set or 0 = off (as before). Returns the ISO cut-off; '' (off) is below every date."""
    n = int(os.environ.get("MAX_AGE_DAYS") or 0)
    if n <= 0:
        return ""
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=n)).replace(microsecond=0).isoformat()

TLD_CC = {"de": "DE", "at": "AT", "pl": "PL", "fr": "FR", "it": "IT", "es": "ES", "nl": "NL", "be": "BE",
          "cz": "CZ", "sk": "SK", "se": "SE", "dk": "DK", "fi": "FI", "pt": "PT", "ie": "IE", "hu": "HU",
          "ro": "RO", "lu": "LU", "gr": "GR"}
NON_EUR = {"PL", "CZ", "SE", "DK", "HU", "RO", "CH"}
SKIP_BRAND = {"", "default", "default title", "unknown", "n/a", "none", "sonstige", "autre", "other", "divers"}
LEGAL = r"\b(gmbh|co|kg|ag|sas|sa|sarl|srl|spa|ltd|inc|llc|bv|nv|sp|z|o|oo|s\.?a\.?|international|europe|official)\b"
STOP = set("""
a an and the of for with by in on to new neu nouveau nuovo nuevo nowy nowosc
der die das und mit fur von im in am zum zur ein eine fuer
de la le les et pour avec du des au aux en un une
il lo gli e con per di del della da al
el los las y con para del un una
i z w na do dla od oraz
het een en met voor van
och med for av
default title variant size grosse taille formato rozmiar
""".split())
UNITS = {
    "ml": ("ml", 1), "l": ("ml", 1000), "ltr": ("ml", 1000), "liter": ("ml", 1000), "cl": ("ml", 10),
    "g": ("g", 1), "gr": ("g", 1), "gramm": ("g", 1), "kg": ("g", 1000), "mg": ("mg", 1),
    "caps": ("pcs", 1), "kapseln": ("pcs", 1), "capsules": ("pcs", 1), "gelules": ("pcs", 1), "kaps": ("pcs", 1),
    "tabs": ("pcs", 1), "tabletten": ("pcs", 1), "tablets": ("pcs", 1), "comprimes": ("pcs", 1),
    "stk": ("pcs", 1), "stuck": ("pcs", 1), "pcs": ("pcs", 1), "st": ("pcs", 1), "szt": ("pcs", 1),
    "x": ("x", 1), "pack": ("x", 1), "er": ("x", 1),
    "oz": ("oz", 1),
}
SIZE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(" + "|".join(sorted(UNITS, key=len, reverse=True)) + r")\b")


def unaccent(t):
    return "".join(ch for ch in unicodedata.normalize("NFKD", t) if not unicodedata.combining(ch))


def norm_brand(v):
    b = unaccent((v or "").lower()).replace("®", "").replace("™", "")
    b = re.sub(r"[^a-z0-9& ]+", " ", b)
    b = re.sub(LEGAL, " ", b)
    return re.sub(r"\s+", " ", b).strip()


SYN_GROUPS = """
cat katze katzen chat chats gatto gatti kot kota kat katt cats feline
dog hund hunde chien chiens cane cani pies psa hond dogs canine
kitten chaton gattino kocie
puppy welpe welpen chiot cucciolo szczenie junior
adult adulte adulto dorosly adults
senior senioren
wet nassfutter nourriture humide umido mokra pate pâtée
dry trockenfutter croquettes crocchette secco sucha kibble
chicken huhn huhner hahnchen poulet pollo kurczak kip chicken
beef rind rindfleisch boeuf manzo wolowina rund
salmon lachs saumon salmone losos zalm
tuna thunfisch thon tonno tunczyk tonijn
lamb lamm agneau agnello jagniecina lam
duck ente canard anatra kaczka eend
turkey truthahn pute dinde tacchino indyk kalkoen
veal kalb veau vitello cielecina
fish fisch poisson pesce ryba vis
shrimp garnelen crevettes gamberetti krewetki
rabbit kaninchen lapin coniglio krolik konijn
liver leber foie fegato watrobka
rice reis riz riso ryz
sauce sosse sossen jelly gelee gelatina galaretka
cream creme crema krem cream
face gesicht visage viso twarz
body korper corps corpo cialo
eye auge augen yeux occhi oczy
hand hande mains mani dlonie
hair haar haare cheveux capelli wlosy
night nacht nuit notte noc
day tag jour giorno dzien
serum serum siero
cleanser reinigung nettoyant detergente oczyszczajacy cleansing
sun sonne solaire solare spf
oil ol huile olio olejek
milk milch lait latte mleczko
edp parfum perfumowana profumo eaudeparfum
edt toilette toaletowa eautoilette
shampoo shampoing szampon champu
mask maske masque maschera maska mascarilla
mascara tusz
lipstick lippenstift pomadka rossetto
water wasser eau acqua woda
""".strip().splitlines()
SYN = {}
for line in SYN_GROUPS:
    ws = line.split()
    for w in ws:
        SYN.setdefault(w, ws[0])
GENERIC = set("food futter nourriture alimento karma voer cibo alimentation aliment snack snacks treat treats "
              "pack packung lot set sparpaket multipack vorteilspack mega economy bundle "
              "productgroup sac beutel dose dosen boite barquette tray pouch pouches sachet sachets "
              "gr groesse".split())
PACK_RE = re.compile(r"(\d+)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(" + "|".join(sorted(UNITS, key=len, reverse=True)) + r")\b")


def parse(title, brand):
    t = unaccent(title.lower()).replace("ß", "ss")
    t = re.sub(r"productgroup \d+", " ", t)
    sizes = set()
    packs = PACK_RE.findall(t)
    for n, num, unit in packs:
        base, mult = UNITS[unit]
        sizes.add(f"{int(n)}x{float(num.replace(',', '.')) * mult:g}{base}")
    t = PACK_RE.sub(" ", t)
    for num, unit in SIZE_RE.findall(t):
        base, mult = UNITS[unit]
        if base == "x":
            continue
        val = float(num.replace(",", ".")) * mult
        tag = f"{val:g}{base}"
        if not any(s.endswith("x" + tag) for s in sizes):
            sizes.add(tag)
    if packs:      # a pack title often also repeats the unit size or the total: keep only the pack
        sizes = {s for s in sizes if "x" in s}
    t = SIZE_RE.sub(" ", t)
    words = re.findall(r"[a-z0-9]+", t)
    bw = set(brand.split())
    nums = tuple(sorted(w for w in words if w.isdigit() and len(w) < 6))
    toks = frozenset(SYN.get(w, w) for w in words
                     if not w.isdigit() and len(w) > 1 and w not in STOP and w not in bw and w not in GENERIC)
    return tuple(sorted(sizes)), nums, toks


def country(url, market):
    tld = urlparse(url).netloc.lower().rsplit(".", 1)[-1]
    if tld in TLD_CC:
        return TLD_CC[tld]
    m = market.rsplit("-", 1)[-1].upper()
    return m if len(m) == 2 and m != "EU" else "EU"


def load(pairs):
    rows = []  # brand, shop, cc, gtin, sizes, nums, toks, price, compare, title
    for pair in pairs:
        db, market = pair.split(":")
        c = sqlite3.connect(db)
        stores = {u for (u,) in c.execute("select url from stores where active=1 and market=?", (market,))}
        latest = {}
        for sid, url in c.execute("select id, store_url from snapshots where status='ok' and taken_at >= ? "
                                  "order by taken_at", (fresh_since(),)):
            if url in stores:
                latest[url] = sid
        for url, sid in latest.items():
            cc = country(url, market)
            for title, vt, vendor, price, comp, avail, gtin in c.execute(
                    "select product_title, variant_title, vendor, price, compare_at_price, available, gtin "
                    "from variants where snapshot_id=?", (sid,)):
                b = norm_brand(vendor)
                if b in SKIP_BRAND or len(b) < 2 or not price or price <= 0 or not avail:
                    continue
                full = f"{title or ''} {'' if (vt or '').lower() in ('default title', 'default') else vt or ''}"
                s, n, tk = parse(full, b)
                rows.append((b, url, cc, (gtin or "").strip(), s, n, tk, float(price), comp or 0, full.strip()[:90]))
    return rows


def cluster(rows):
    """Returns {cluster_id: [row,...]} per brand. GTIN first, then title rule."""
    by_brand = defaultdict(list)
    for r in rows:
        by_brand[r[0]].append(r)
    clusters = []
    for b, rs in by_brand.items():
        parent = list(range(len(rs)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def union(i, j):
            pi, pj = find(i), find(j)
            if pi != pj:
                parent[pj] = pi
        g_first = {}
        exact = {}
        for i, r in enumerate(rs):
            if r[3] and len(r[3]) >= 8 and not r[3].startswith("2"):   # 2xxxxx = shop-internal codes
                if r[3] in g_first:
                    union(g_first[r[3]], i)
                else:
                    g_first[r[3]] = i
            k = (r[4], r[5], r[6])
            if k in exact:
                union(exact[k], i)
            else:
                exact[k] = i
        # fuzzy: same sizes + same numbers, Jaccard >= .75 (only between distinct exact keys)
        groups = defaultdict(list)
        for k, i in exact.items():
            if k[0] and k[2]:          # need a size to fuzzy-merge (avoids merging shades/variants)
                groups[(k[0], k[1])].append((k[2], i))
        for lst in groups.values():
            if len(lst) > 400:
                continue
            for a in range(len(lst)):
                ta, ia = lst[a]
                for bb in range(a + 1, len(lst)):
                    tb, ib = lst[bb]
                    inter = len(ta & tb)
                    if inter and inter / len(ta | tb) >= 0.8:
                        union(ia, ib)
        # language-neutral pass: words of this brand seen in 2+ countries (line names like "effaclar",
        # "anthelios", "carny") + the same size and numbers => same product, even if the rest of the
        # title is in another language.  Needs a size, 1+ neutral word, and neutral words >= half of each title.
        seen = defaultdict(set)
        for r in rs:
            for w in r[6]:
                seen[w].add(r[2])
        neutral = {w for w, ccs in seen.items() if len(ccs) >= 2}
        key2 = {}
        for i, r in enumerate(rs):
            if not r[4] or not r[6]:
                continue
            nt = r[6] & neutral
            if not nt or len(nt) * 2 < len(r[6]):
                continue
            k = (r[4], r[5], frozenset(nt))
            if k in key2:
                union(key2[k], i)
            else:
                key2[k] = i
        cl = defaultdict(list)
        for i, r in enumerate(rs):
            cl[find(i)].append(r)
        clusters.extend(cl.values())
    return clusters


def main():
    out_path, pairs = sys.argv[1], sys.argv[2:]
    rows = load(pairs)
    clusters = cluster(rows)
    brand = defaultdict(lambda: {"shops": set(), "cc": set(), "offers": 0, "disc": 0, "gaps": []})
    for r in rows:
        B = brand[r[0]]
        B["shops"].add(r[1]); B["cc"].add(r[2]); B["offers"] += 1
        if r[8] and r[8] > r[7]:
            B["disc"] += 1
    samples = []
    for cl in clusters:
        b = cl[0][0]
        pools = defaultdict(dict)
        for r in cl:
            pool = r[2] if r[2] in NON_EUR else "EUR"
            pools[pool][r[1]] = min(r[7], pools[pool].get(r[1], 1e12))
        for pool, best in pools.items():
            if len(best) >= int(__import__("os").environ.get("MINSHOPS", "3")):
                lo, hi = min(best.values()), max(best.values())
                if hi / lo < 4:   # larger ratio = almost surely a pack/size mismatch
                    ex = min(cl, key=lambda r: len(r[9]))[9]
                    cheap = min(best, key=best.get); dear = max(best, key=best.get)
                    cc = {r[1]: r[2] for r in cl}
                    brand[b]["gaps"].append((round(hi / lo - 1, 3), pool, len(best), lo, hi, ex, cc[cheap], cc[dear]))
                    samples.append((b, pool, sorted({(r[2], r[9], r[7]) for r in cl})[:6]))
    res = []
    for b, B in brand.items():
        if len(B["shops"]) < 4:
            continue
        g = sorted(B["gaps"], reverse=True)
        med = sorted(x[0] for x in g)[len(g) // 2] if g else 0
        res.append({"brand": b, "shops": len(B["shops"]), "countries": sorted(B["cc"]), "offers": B["offers"],
                    "disc_share": round(B["disc"] / B["offers"], 2), "matched_3plus": len(g),
                    "median_gap": med, "over30": round(sum(1 for x in g if x[0] > .3) / len(g), 2) if g else 0,
                    "top": g[:5]})
    res.sort(key=lambda r: (r["matched_3plus"], r["shops"]), reverse=True)
    json.dump({"brands": res, "samples": samples[:4000]}, open(out_path, "w"), ensure_ascii=False)
    for r in res[:25]:
        print(r["brand"], r["shops"], len(r["countries"]), r["offers"], r["matched_3plus"], r["median_gap"])


if __name__ == "__main__":
    main()
