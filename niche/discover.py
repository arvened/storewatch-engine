"""Find new shops for the niches (output goes to the PRIVATE data repository only).

classify  Read the Web Data Commons list of domains that publish schema.org Product markup
          (Common Crawl, University of Mannheim), keep EU country domains with enough products,
          open each home page once (robots.txt honoured, EUPriceIndexBot) and sort it into a
          niche by words in the title, description and menu. Writes discovery/<niche>.txt.
check     Test candidates with `storewatch check` (same reader as the nightly collection).
          Readable shops are appended to the niche's store file, marked "# auto <date>".

Public log: counts only, never domains.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storewatch.http import FetchError, HttpClient  # noqa: E402

EU_TLDS = {"de", "at", "pl", "fr", "it", "es", "nl", "be", "cz", "sk", "se", "dk", "fi", "pt",
           "ie", "hu", "ro", "gr", "si", "hr", "lt", "lv", "ee", "lu", "bg", "eu"}
MIN_ENTITIES = 40

# niche type -> words (lower case, matched as substrings of title/description/menu text)
WORDS = {
    "chocolate": ["schokolade", "czekolad", "chocolat", "cioccolat", "chocolade", "pralin", "chocolatier", "confiserie"],
    "tea": ["teeshop", "teehaus", "grüntee", "schwarztee", "herbat", "thé ", "thés", "matcha", "oolong", "theewinkel", "loose leaf", "tè "],
    "cheese": ["käse", "fromage", "formaggi", "quesos", "kaasmakerij", "kaashandel", "fromagerie", "sery długo", "serowar"],
    "cosmetics": ["kosmetik", "kosmetyk", "cosmétique", "cosmetici", "cosmética", "cosmetica", "hautpflege", "pielęgnac", "skincare", "soin visage", "maquillage"],
    "perfume": ["parfum", "perfum", "profum", "eau de toilette", "düfte", "fragrance"],
    "k-beauty": ["korean skincare", "koreanische", "koreańsk", "coréen", "coreana", "k-beauty", "kbeauty", "korean beauty"],
    "petfood": ["tierfutter", "hundefutter", "katzenfutter", "karma dla", "croquettes", "animalerie", "crocchette", "pienso", "dierenvoer", "hondenvoer", "zoohandlung", "zoologisch"],
    "pet-health": ["tierapotheke", "tierarznei", "weterynar", "vétérinaire", "farmacia veterinaria", "dierenapotheek", "parapharmacie animale"],
    "supplements": ["nahrungsergänzung", "suplement diety", "suplementy", "complément alimentaire", "compléments alimentaires", "integratori", "suplementos", "voedingssupplement", "kosttillskott", "vitamine"],
    "sports-nutrition": ["sportnahrung", "sporternährung", "odżywki", "whey", "nutrition sportive", "integratori sportivi", "nutrición deportiva", "sportvoeding", "kreatin", "creatine", "protein"],
    "pharmacy-otc": ["apotheke", "apteka", "pharmacie", "farmacia", "apotheek", "lékárna", "apotek", "parafarmacia"],
    "contact-lenses": ["kontaktlinsen", "soczewki", "lentilles", "lenti a contatto", "lentillas", "contactlenzen", "kontaktní čočky"],
    "printer-ink": ["druckerpatronen", "toner", "tusze", "cartouche", "cartucce", "cartuchos", "inktpatronen", "tintenpatronen"],
    "olive-oil": ["olivenöl", "oliwa z oliwek", "huile d'olive", "olio extravergine", "olio evo", "aceite de oliva", "olijfolie"],
    "coffee-capsules": ["kaffeekapseln", "kapsułki", "capsules café", "capsule caffè", "cápsulas", "koffiecups", "nespresso kompatib", "compatibles nespresso"],
    "baby-essentials": ["babyartikel", "windeln", "pieluch", "couches bébé", "pannolini", "pañales", "luiers", "babynahrung", "puériculture", "babyausstattung"],
    "toys": ["spielwaren", "spielzeug", "zabawki", "jouets", "giocattoli", "juguetes", "speelgoed", "lego"],
    "trading-cards": ["sammelkarten", "trading card", "pokémon", "pokemon", "magic the gathering", "yu-gi-oh", "one piece card"],
    "sneakers": ["sneaker", "buty sportowe", "baskets", "zapatillas"],
    "gadgets": ["saugroboter", "robot sprzątający", "aspirateur robot", "robot aspirapolvere", "robot aspirador", "powerbank", "powerstation", "3d-drucker", "drukarki 3d", "imprimante 3d", "e-scooter", "hulajnog", "smart home"],
    "balcony-solar": ["balkonkraftwerk", "steckersolar", "photovoltaik", "fotowoltaik", "panneaux solaires", "fotovoltaico", "placas solares", "zonnepanelen", "stromspeicher"],
    "board-games": ["brettspiele", "gesellschaftsspiele", "gry planszowe", "jeux de société", "giochi da tavolo", "juegos de mesa", "bordspellen", "deskové hry"],
    "bike-parts": ["fahrradteile", "fahrradzubehör", "radsport", "części rowerowe", "pièces vélo", "ricambi bici", "componentes bicicleta", "fietsonderdelen", "bike parts"],
    "cookware": ["kochgeschirr", "küchenmesser", "garnki", "naczynia kuchenne", "ustensiles de cuisine", "couteaux de cuisine", "pentole", "menaje de cocina", "kookgerei", "keukenmessen"],
    "tools": ["elektrowerkzeug", "werkzeughandel", "werkzeug", "elektronarzędzia", "narzędzia", "outillage", "utensileria", "herramientas", "gereedschap", "nářadí"],
    "outdoor": ["outdoorausrüstung", "outdoor-ausrüstung", "bergsport", "sprzęt turystyczny", "équipement outdoor", "randonnée", "alpinismo", "escalada", "kampeerwinkel", "turistické vybavení"],
    "building-renovation": ["sanitär", "badausstattung", "heizungstechnik", "armatury łazienkowe", "łazienki", "sanitaire", "salle de bain", "rubinetteria", "arredo bagno", "fontanería", "sanitair", "koupelny"],
    "coffee": ["kaffeerösterei", "rösterei", "kaffeebohnen", "palarnia kawy", "kawa ziarnista", "torréfacteur", "torrefazione", "tostadero", "koffiebranderij", "specialty coffee"],
}
# niche type -> registry id (or "{cc}" pattern) for readable shops; None = keep as candidate only
TARGET = {
    "chocolate": "choco", "tea": "tea", "cheese": "cheese-{cc}", "cosmetics": "cosmetics-{cc}",
    "perfume": "perfume", "k-beauty": "kbeauty", "petfood": "pet-{cc}", "pet-health": "pet-health",
    "supplements": "supplements", "sports-nutrition": "sport-{cc}", "pharmacy-otc": "pharmacy-otc",
    "contact-lenses": "lenses", "printer-ink": "ink-{cc}", "olive-oil": "oil-{cc}",
    "coffee-capsules": "capsules", "baby-essentials": "baby", "toys": "toys-eu",
    "trading-cards": "cards", "sneakers": "sneakers", "gadgets": "gadgets", "balcony-solar": "solar-{cc}",
    "board-games": "boardgames-eu", "bike-parts": "bike-eu", "cookware": "kitchen-eu", "tools": "tools-eu",
    "outdoor": "outdoor-eu", "building-renovation": "build-eu",
    "coffee": None,
}
CC = {"at": "de", "be": "fr", "eu": "eu"}


def page_text(body: str) -> str:
    t = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    d = re.search(r"""<meta[^>]+name=["']description["'][^>]+content=["']([^"']*)""", body, re.I)
    links = re.findall(r"<a\b[^>]*>(.*?)</a>", body[:400000], re.I | re.S)
    menu = " ".join(re.sub(r"<[^>]+>", " ", x) for x in links[:400])
    title = html.unescape((t.group(1) if t else "").strip())
    return title, html.unescape(" ".join([title, d.group(1) if d else "", menu])).lower()


def score(text: str, head: str) -> tuple[str | None, int]:
    best, best_n, second = None, 0, 0
    for niche, words in WORDS.items():
        hits = {w for w in words if w in text}
        n = len(hits) + (2 if any(w in head for w in hits) else 0)
        if n > best_n:
            best, second, best_n = niche, best_n, n
        elif n > second:
            second = n
    if best_n >= 3 and best_n > second:
        return best, best_n
    return None, best_n


def known_hosts(data: Path) -> set[str]:
    hosts = set()
    for f in (data / "stores").glob("*.txt"):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.search(r"https?://([^/\s|]+)", line)
            if m:
                hosts.add(m.group(1).lower().removeprefix("www."))
    return hosts


def classify(stats: str, out: Path, limit: int) -> None:
    data = out.parent
    out.mkdir(parents=True, exist_ok=True)
    seen_f = out / "seen.txt"
    seen = set(seen_f.read_text().split()) if seen_f.exists() else set()
    skip = known_hosts(data) | seen
    rows = []
    with open(stats, encoding="utf-8", errors="replace") as f:
        next(f)
        for line in f:
            p = line.split("\t")
            if len(p) < 3:
                continue
            dom = p[0].strip().lower().rstrip(".").removeprefix("www.")
            if dom.rsplit(".", 1)[-1] not in EU_TLDS or dom in skip:
                continue
            try:
                ent = int(float(p[2]))
            except ValueError:
                continue
            if ent >= MIN_ENTITIES:
                rows.append((ent, dom))
    rows.sort(reverse=True)
    todo = rows[:limit]
    print(f"EU domains with >= {MIN_ENTITIES} products not yet seen: {len(rows)}; opening {len(todo)}")
    client_local = __import__("threading").local()

    def one(item):
        ent, dom = item
        c = getattr(client_local, "c", None) or HttpClient(delay=0, timeout=12, retries=0)
        client_local.c = c
        for base in (f"https://{dom}", f"https://www.{dom}"):
            try:
                if not c.allowed(base, base + "/"):
                    return dom, None, 0, "", ent, "robots"
            except Exception:
                continue
            try:
                r = c.get(base + "/", accept="text/html")
            except Exception:                          # any network/decoding problem: try next form
                continue
            if r.status == 200 and r.body:
                try:
                    title, text = page_text(r.body)
                    niche, n = score(text, title.lower())
                except Exception:
                    return dom, None, 0, "", ent, "noanswer"
                return dom, niche, n, title, ent, base
        return dom, None, 0, "", ent, "noanswer"

    found: dict[str, list[str]] = {}
    stats_n = {"robots": 0, "noanswer": 0, "unsorted": 0}
    with cf.ThreadPoolExecutor(24) as ex:
        for dom, niche, n, title, ent, base in ex.map(one, todo):
            seen.add(dom)
            if base in ("robots", "noanswer"):
                stats_n[base] += 1
            elif not niche:
                stats_n["unsorted"] += 1
            else:
                cc = dom.rsplit(".", 1)[-1]
                clean = re.sub(r"[|#\s]+", " ", title)[:70].strip()
                found.setdefault(niche, []).append(f"{base} | {clean}   # cc={CC.get(cc, cc)} score={n} products={ent}")
    seen_f.write_text("\n".join(sorted(seen)) + "\n")
    day = dt.date.today().isoformat()
    for niche, lines in found.items():
        f = out / f"{niche}.txt"
        old = f.read_text(encoding="utf-8").splitlines() if f.exists() else [f"# Кандидаты из Web Data Commons (не проверены). Формат: адрес | заголовок   # страна, баллы, товаров"]
        f.write_text("\n".join(old + [f"# --- {day}"] + lines) + "\n", encoding="utf-8")
    print("sorted into niches:", {k: len(v) for k, v in sorted(found.items())})
    print("not sorted:", stats_n)


# --- New regions (decision 21.12.2026: USA first, then Brazil and Mexico, small start) ---------
# Same Web Data Commons list, but domains of the region; the home page must show the region's
# currency (Shopify.currency / priceCurrency / og price currency). Readable shops are only listed
# as candidates (discovery-<region>/checked.tsv): they join a store list by hand, after the owner
# has seen the list.
REGIONS = {
    "us": {"suffixes": (".com", ".us"), "currency": "USD", "country": "US", "need_currency": True},
    "br": {"suffixes": (".com.br", ".br"), "currency": "BRL", "country": "BR", "need_currency": False},
    "mx": {"suffixes": (".com.mx", ".mx"), "currency": "MXN", "country": "MX", "need_currency": False},
    # Precivista niche research (24.12.2026): wider word sets, separate folders discovery-<key>,
    # candidates only, nothing joins a store list. Canada: .ca only (.com stays the USA).
    "ca": {"suffixes": (".ca",), "currency": "CAD", "country": "CA", "need_currency": False},
    "cl": {"suffixes": (".cl",), "currency": "CLP", "country": "CL", "need_currency": False},
    "co": {"suffixes": (".com.co", ".co"), "currency": "COP", "country": "CO", "need_currency": True},
    "br-wide": {"suffixes": (".com.br", ".br"), "currency": "BRL", "country": "BR", "need_currency": False},
    "mx-wide": {"suffixes": (".com.mx", ".mx"), "currency": "MXN", "country": "MX", "need_currency": False},
    "us-wide": {"suffixes": (".com", ".us"), "currency": "USD", "country": "US", "need_currency": True},
}
REGION_WORDS = {
    "us": {
        "cosmetics": ["skincare", "skin care", "makeup", "cosmetics", "beauty products", "haircare", "hair care",
                      "moisturizer", "serum", "cleanser", "lipstick", "sunscreen", "k-beauty"],
        "petfood": ["dog food", "cat food", "pet food", "pet supplies", "dog treats", "cat treats", "cat litter",
                    "pet store", "kibble", "for dogs", "for cats", "pet shop"],
        "toys": ["toys", "toy store", "toy shop", "puzzles", "board games", "plush", "lego", "dolls",
                 "action figures", "educational toys", "stem toys", "baby toys"],
        "electronics": ["electronics", "headphones", "earbuds", "laptops", "smartphones", "speakers", "chargers",
                        "smart home", "cameras", "gaming", "monitors", "tablets", "power bank", "drones"],
    },
    "br": {
        "cosmetics": ["cosméticos", "cosmeticos", "maquiagem", "skincare", "cuidados com a pele", "perfumaria",
                      "beleza", "hidratante", "batom", "protetor solar", "cabelos"],
        "petfood": ["ração", "racao", "pet shop", "petshop", "cães", "gatos", "cachorro", "petiscos",
                    "areia para gatos", "rações", "mundo pet"],
        "electronics": ["eletrônicos", "eletronicos", "celulares", "smartphones", "fones de ouvido", "informática",
                        "notebooks", "caixa de som", "carregadores", "smartwatch", "games", "acessórios para celular"],
    },
    "mx": {
        "cosmetics": ["maquillaje", "cosméticos", "cosmeticos", "cuidado de la piel", "skincare", "belleza",
                      "perfumería", "labiales", "protector solar", "cuidado del cabello", "dermocosmética"],
        "petfood": ["alimento para perro", "alimento para gato", "croquetas", "mascotas", "perros", "gatos",
                    "premios para perro", "arena para gato", "tienda de mascotas", "pet shop"],
        "electronics": ["electrónica", "electronica", "celulares", "audífonos", "audifonos", "computadoras",
                        "laptops", "bocinas", "cargadores", "videojuegos", "pantallas", "smartwatch"],
    },
}
_ES_WIDE = {
    "cosmetics": ["maquillaje", "cosméticos", "cosmeticos", "cuidado de la piel", "skincare", "dermocosmética",
                  "labiales", "protector solar", "sérum", "serum", "cremas faciales", "k-beauty"],
    "perfume": ["perfumes", "perfumería", "perfumeria", "fragancias", "eau de parfum", "eau de toilette",
                "colonias", "perfume original", "decants"],
    "haircare": ["cuidado del cabello", "shampoo", "champú", "acondicionador", "tratamiento capilar",
                 "keratina", "tintes", "cabello rizado", "mascarilla capilar", "productos para el cabello"],
    "petfood": ["alimento para perro", "alimento para gato", "concentrado para perros", "croquetas", "mascotas",
                "arena para gato", "tienda de mascotas", "pet shop", "snacks para perros", "petshop"],
    "electronics": ["electrónica", "electronica", "celulares", "audífonos", "audifonos", "computadores",
                    "computadoras", "laptops", "parlantes", "bocinas", "cargadores", "videojuegos", "smartwatch"],
    "coffee": ["café de especialidad", "cafe de especialidad", "café en grano", "cafe en grano", "café molido",
               "tostadores", "tostaduría", "cafetera", "cápsulas de café", "café orgánico", "métodos de filtrado"],
    "supplements": ["suplementos", "proteína", "proteina", "whey", "creatina", "vitaminas", "colágeno",
                    "colageno", "nutrición deportiva", "pre entreno", "multivitamínico"],
    "toys": ["juguetes", "jugueteria", "juguetería", "juegos de mesa", "peluches", "muñecas", "lego",
             "rompecabezas", "juguetes didácticos", "figuras de acción"],
    "wine": ["vinos", "viña", "vina", "bodega", "cabernet", "carmenere", "carménère", "malbec", "espumantes",
             "tienda de vinos", "vino tinto", "licores"],
}
REGION_WORDS_WIDE = {
    "ca": {
        "cosmetics": ["skincare", "skin care", "makeup", "cosmetics", "beauty products", "moisturizer", "serum",
                      "cleanser", "sunscreen", "k-beauty", "soins de la peau", "maquillage", "cosmétiques"],
        "petfood": ["dog food", "cat food", "pet food", "pet supplies", "dog treats", "cat litter", "pet store",
                    "kibble", "nourriture pour chien", "nourriture pour chat", "animalerie", "pet shop"],
        "electronics": ["electronics", "headphones", "earbuds", "laptops", "smartphones", "speakers", "chargers",
                        "smart home", "cameras", "gaming", "monitors", "électronique", "écouteurs"],
        "toys": ["toys", "toy store", "puzzles", "board games", "plush", "lego", "dolls", "jouets",
                 "jeux de société", "educational toys", "stem toys"],
        "coffee": ["specialty coffee", "coffee beans", "whole bean", "roastery", "roasters", "espresso",
                   "single origin", "café de spécialité", "torréfacteur", "grains de café", "pour over"],
        "supplements": ["supplements", "vitamins", "protein powder", "whey", "creatine", "natural health",
                        "probiotics", "collagen", "suppléments", "vitamines", "pre-workout"],
        "haircare": ["hair care", "haircare", "shampoo", "conditioner", "hair mask", "curly hair", "hair oil",
                     "soins capillaires", "hair products", "salon professional"],
    },
    "cl": {k: _ES_WIDE[k] for k in ("cosmetics", "perfume", "petfood", "electronics", "coffee",
                                     "supplements", "toys", "wine")},
    "co": {k: _ES_WIDE[k] for k in ("cosmetics", "perfume", "haircare", "petfood", "electronics", "coffee",
                                     "supplements", "toys")},
    "mx-wide": {k: _ES_WIDE[k] for k in ("cosmetics", "perfume", "haircare", "petfood", "electronics", "coffee",
                                          "supplements", "toys", "wine")},
    "br-wide": {
        "cosmetics": ["cosméticos", "cosmeticos", "maquiagem", "skincare", "cuidados com a pele", "hidratante",
                      "batom", "protetor solar", "sérum", "dermocosméticos", "k-beauty"],
        "perfume": ["perfumes", "perfumaria", "fragrâncias", "fragrancias", "eau de parfum", "eau de toilette",
                    "colônias", "perfumes importados", "decants", "perfume árabe"],
        "haircare": ["cabelos", "shampoo", "condicionador", "máscara capilar", "cronograma capilar", "cachos",
                     "tratamento capilar", "finalizador", "progressiva", "produtos para cabelo"],
        "petfood": REGION_WORDS["br"]["petfood"],
        "electronics": REGION_WORDS["br"]["electronics"],
        "coffee": ["café especial", "cafés especiais", "café em grãos", "cafe em graos", "café torrado",
                   "torrefação", "cafeteira", "cápsulas de café", "café moído", "microlote"],
        "supplements": ["suplementos", "whey", "creatina", "vitaminas", "colágeno", "pré-treino", "proteína",
                        "nutrição esportiva", "multivitamínico"],
        "toys": ["brinquedos", "brinquedo", "jogos de tabuleiro", "pelúcias", "bonecas", "lego",
                 "quebra-cabeça", "brinquedos educativos"],
        "wine": ["vinhos", "vinho tinto", "espumantes", "vinícola", "importadora de vinhos", "malbec",
                 "cabernet", "rótulos"],
    },
}
_ADULT = {
    "en": ["sex toys", "adult toys", "vibrators", "lingerie", "sexual wellness", "pleasure products", "lubricant",
           "adult store", "couples toys", "dildo", "18+"],
    "fr": ["sextoys", "jouets pour adultes", "vibromasseurs", "boutique érotique", "lubrifiant", "lingerie sexy"],
    "es": ["sex shop", "juguetes sexuales", "juguetes para adultos", "vibradores", "lubricantes", "lencería",
           "bienestar sexual", "tienda erótica", "consoladores", "18+", "productos eróticos"],
    "pt": ["sex shop", "brinquedos eróticos", "brinquedos adultos", "vibradores", "lubrificantes", "lingerie",
           "bem-estar sexual", "produtos eróticos", "sexshop", "18+", "cosméticos sensuais"],
}
REGION_WORDS_WIDE["ca"]["adult"] = _ADULT["en"] + _ADULT["fr"]
for _k in ("cl", "co", "mx-wide"):
    REGION_WORDS_WIDE[_k]["adult"] = _ADULT["es"]
REGION_WORDS_WIDE["br-wide"]["adult"] = _ADULT["pt"]
REGION_WORDS_WIDE["us-wide"] = {**REGION_WORDS["us"], "adult": _ADULT["en"],
                                "supplements": REGION_WORDS_WIDE["ca"]["supplements"][:7] + ["pre-workout"],
                                "coffee": REGION_WORDS_WIDE["ca"]["coffee"][:7] + ["pour over"]}
REGION_WORDS.update(REGION_WORDS_WIDE)
CURRENCY_RES = [
    re.compile(r'Shopify\.currency\s*=\s*\{\s*"active"\s*:\s*"([A-Z]{3})"'),
    re.compile(r'"priceCurrency"\s*:\s*"([A-Z]{3})"'),
    re.compile(r'(?:og|product):price:currency"\s+content="([A-Z]{3})"'),
    re.compile(r'"currency(?:Code)?"\s*:\s*"([A-Z]{3})"'),
]
SHOPIFY_COUNTRY = re.compile(r'Shopify\.country\s*=\s*"([A-Z]{2})"')


def page_currency(body: str) -> tuple[set[str], str | None]:
    """Currencies the home page names, and Shopify's shop country if it is a Shopify shop."""
    cur = set()
    for rx in CURRENCY_RES:
        cur.update(rx.findall(body[:600000]))
    m = SHOPIFY_COUNTRY.search(body)
    return cur, (m.group(1) if m else None)


def region_ok(body: str, reg: dict) -> tuple[bool, str]:
    cur, country = page_currency(body)
    if country and country != reg["country"]:
        return False, f"country {country}"
    if cur and reg["currency"] not in cur:
        return False, "currency " + ",".join(sorted(cur))
    if not cur and reg["need_currency"]:
        return False, "no currency"
    return True, reg["currency"] if reg["currency"] in cur else "tld"


def in_region(dom: str, reg: dict) -> bool:
    return dom.endswith(reg["suffixes"])   # ".com.br" ends with ".br", so ".com" stays the USA


def score_words(words: dict, text: str, head: str) -> tuple[str | None, int]:
    best, best_n, second = None, 0, 0
    for niche, ws in words.items():
        hits = {w for w in ws if w in text}
        n = len(hits) + (2 if any(w in head for w in hits) else 0)
        if n > best_n:
            best, second, best_n = niche, best_n, n
        elif n > second:
            second = n
    if best_n >= 3 and best_n > second:
        return best, best_n
    return None, best_n


def classify_region(stats: str, out: Path, region: str, limit: int) -> None:
    reg, words = REGIONS[region], REGION_WORDS[region]
    out.mkdir(parents=True, exist_ok=True)
    seen_f = out / "seen.txt"
    seen = set(seen_f.read_text().split()) if seen_f.exists() else set()
    rows = []
    with open(stats, encoding="utf-8", errors="replace") as f:
        next(f)
        for line in f:
            p = line.split("\t")
            if len(p) < 3:
                continue
            dom = p[0].strip().lower().rstrip(".").removeprefix("www.")
            if dom in seen or not in_region(dom, reg):
                continue
            try:
                ent = int(float(p[2]))
            except ValueError:
                continue
            if ent >= MIN_ENTITIES:
                rows.append((ent, dom))
    rows.sort(reverse=True)
    todo = rows[:limit]
    print(f"{region}: domains with >= {MIN_ENTITIES} products not yet seen: {len(rows)}; opening {len(todo)}")
    client_local = __import__("threading").local()

    def one(item):
        ent, dom = item
        c = getattr(client_local, "c", None) or HttpClient(delay=0, timeout=12, retries=0)
        client_local.c = c
        for base in (f"https://{dom}", f"https://www.{dom}"):
            try:
                if not c.allowed(base, base + "/"):
                    return dom, None, 0, "", ent, "robots", ""
            except Exception:
                continue
            try:
                r = c.get(base + "/", accept="text/html")
            except Exception:
                continue
            if r.status == 200 and r.body:
                try:
                    ok, why = region_ok(r.body, reg)
                    if not ok:
                        return dom, None, 0, "", ent, "other-region", why
                    title, text = page_text(r.body)
                    niche, n = score_words(words, text, title.lower())
                except Exception:
                    return dom, None, 0, "", ent, "noanswer", ""
                return dom, niche, n, title, ent, base, why
        return dom, None, 0, "", ent, "noanswer", ""

    found: dict[str, list[str]] = {}
    stats_n = {"robots": 0, "noanswer": 0, "other-region": 0, "unsorted": 0}
    # A few shops answer so slowly that one thread never returns (br-wide 24.12.2026 hung for hours):
    # stop waiting after REGION_BUDGET_MIN minutes, save what is done, unfinished domains stay unseen.
    budget = float(os.environ.get("REGION_BUDGET_MIN", "90")) * 60
    ex = cf.ThreadPoolExecutor(24)
    futs = [ex.submit(one, item) for item in todo]
    results, stuck = [], 0
    try:
        for fu in cf.as_completed(futs, timeout=budget):
            results.append(fu.result())
    except cf.TimeoutError:
        stuck = sum(1 for fu in futs if not fu.done())
        print(f"time budget reached: {stuck} domains not finished, left for the next run")
    ex.shutdown(wait=False, cancel_futures=True)
    if True:
        for dom, niche, n, title, ent, base, why in results:
            seen.add(dom)
            if base in ("robots", "noanswer", "other-region"):
                stats_n[base] += 1
            elif not niche:
                stats_n["unsorted"] += 1
            else:
                clean = re.sub(r"[|#\s]+", " ", title)[:70].strip()
                found.setdefault(niche, []).append(
                    f"{base} | {clean}   # cc={region} cur={why} score={n} products={ent}")
    seen_f.write_text("\n".join(sorted(seen)) + "\n")
    day = dt.date.today().isoformat()
    for niche, lines in found.items():
        f = out / f"{niche}.txt"
        old = f.read_text(encoding="utf-8").splitlines() if f.exists() else [
            f"# Кандидаты {region.upper()} из Web Data Commons (не проверены). Формат: адрес | заголовок   # регион, валюта, баллы, товаров"]
        f.write_text("\n".join(old + [f"# --- {day}"] + lines) + "\n", encoding="utf-8")
    print("sorted into niches:", {k: len(v) for k, v in sorted(found.items())})
    print("not sorted:", stats_n)
    if stuck:
        sys.stdout.flush()
        os._exit(0)   # stuck threads would keep the interpreter from exiting


EU_CC = {"at", "be", "bg", "hr", "cy", "cz", "dk", "ee", "fi", "fr", "de", "gr", "hu", "ie", "it", "lv", "lt",
         "lu", "mt", "nl", "pl", "pt", "ro", "sk", "si", "es", "se"}
NEW_CC = {"cheese": {"pages": 300, "minutes": 40}, "cosmetics": {"pages": 200, "minutes": 40},
          "petfood": {"pages": 1500, "minutes": 110, "gtin": True}, "sports-nutrition": {"pages": 200, "minutes": 40},
          "printer-ink": {"pages": 300, "minutes": 120}, "olive-oil": {"pages": 200, "minutes": 40},
          "balcony-solar": {"pages": 300, "minutes": 60}}


def new_country(data: Path, tgt: str, niche: str, day: str) -> dict:
    """Add a country line to niches.json (keeps its 2-space format) and an empty store list."""
    cc = tgt.rsplit("-", 1)[-1]
    path = f"stores/{tgt}.txt"
    sf = data / path
    if not sf.exists():
        sf.write_text(f"# {tgt}: страна открыта автопоиском {day} (решение 11.12.2026: новые страны по всем нишам)\n",
                      encoding="utf-8")
    regf = data / "niches.json"
    d = json.loads(regf.read_text())
    entry = {"id": tgt, "niche": niche, "cc": cc, "stores": path, **NEW_CC[niche], "on": True}
    if not any(n["id"] == tgt for n in d["niches"]):
        d["niches"].append(entry)
        regf.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n")
        print(f"new country niche: {tgt}")
    return entry


def registry(data: Path) -> dict:
    return {n["id"]: n for n in json.loads((data / "niches.json").read_text())["niches"]}


def check(out: Path, only: str, per_niche: int = 80) -> None:
    data = out.parent
    reg = registry(data)
    want = set(only.split()) if only.strip() else None
    day = dt.date.today().isoformat()
    jobs = []
    done_f = out / "checked.tsv"
    last: dict[str, str] = {}
    for l in (done_f.read_text().splitlines() if done_f.exists() else []):
        p_ = l.split("\t")
        if len(p_) >= 3:
            last[p_[0]] = p_[2]
    # DISCOVER_RECHECK=1: check again the shops whose last check failed (25.12.2026: slow Brazilian shops)
    recheck = os.environ.get("DISCOVER_RECHECK") == "1"
    done = {u for u, st in last.items() if st == "ok"} if recheck else set(last)
    if recheck:
        print(f"recheck: shops with a failed last check are tried again ({len(last) - len(done)})")
    for f in sorted(out.glob("*.txt")):
        niche = f.stem
        region_dir = out.name.startswith("discovery-")
        if niche == "seen" or (niche not in WORDS and not region_dir):
            continue
        rows = [l for l in f.read_text(encoding="utf-8").splitlines() if l.startswith("http")]
        n = 0
        for l in rows:
            url = l.split("|")[0].strip()
            cc = re.search(r"cc=(\w+)", l).group(1)
            tgt = None if region_dir else TARGET.get(niche)   # regions: candidates only, lists by hand
            tgt = tgt.replace("{cc}", cc) if tgt else None
            if want and (tgt not in want and niche not in want):
                continue
            if url in done or n >= per_niche:
                continue
            n += 1
            jobs.append((url, l, niche, tgt))
    jobs = jobs[:int(os.environ.get("DISCOVER_CHECK_MAX", "500"))]   # fits in one 6-hour job
    print(f"candidates to check: {len(jobs)}")

    def run(job):
        url, line, niche, tgt = job
        try:
            p = subprocess.run([sys.executable, "-m", "storewatch", "check", url], capture_output=True,
                               text=True, timeout=int(os.environ.get("DISCOVER_CHECK_TIMEOUT", "180")),
                               env={**os.environ, "STOREWATCH_BROWSER_PAGES": "15"})
            ok = p.returncode == 0
            facts = " ".join(l.strip() for l in p.stdout.splitlines() if l.startswith(("Платформа", "Товаров")))
        except subprocess.TimeoutExpired:
            ok, facts = False, "timeout"
        return url, line, niche, tgt, ok, facts

    added: dict[str, int] = {}
    results = []
    with cf.ThreadPoolExecutor(8) as ex:
        for url, line, niche, tgt, ok, facts in ex.map(run, jobs):
            results.append(f"{url}\t{niche}\t{'ok' if ok else 'fail'}\t{day}\t{facts}")
            if ok and tgt and tgt not in reg and NEW_CC.get(niche) and tgt.rsplit("-", 1)[-1] in EU_CC:
                # a readable shop in a country this niche does not have yet: open the country (decision 11.12.2026)
                reg[tgt] = new_country(data, tgt, niche, day)
            if ok and tgt and tgt in reg and reg[tgt].get("stores"):
                sf = data / reg[tgt]["stores"]
                name = line.split("|", 1)[1].split("#")[0].strip() or url
                with sf.open("a", encoding="utf-8") as fh:
                    fh.write(f"{url} | {name}   # auto {day}: найден в Web Data Commons, check пройден\n")
                added[tgt] = added.get(tgt, 0) + 1
    with done_f.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(results) + ("\n" if results else ""))
    ok_n = sum(1 for r in results if "\tok\t" in r)
    print(f"checked {len(results)}, readable {ok_n}; added to store lists: {dict(sorted(added.items()))}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["classify", "check", "classify-region"])
    ap.add_argument("a")
    ap.add_argument("b", nargs="?")
    ap.add_argument("--limit", type=int, default=6000)
    ap.add_argument("--only", default="")
    ap.add_argument("--region", choices=sorted(REGIONS), default="us")
    a = ap.parse_args()
    if a.step == "classify-region":
        classify_region(a.a, Path(a.b), a.region, a.limit)
    elif a.step == "classify":
        classify(a.a, Path(a.b), a.limit)
    else:
        check(Path(a.a), a.only)


if __name__ == "__main__":
    main()
