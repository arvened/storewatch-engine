"""Public brand lookup data: for every brand, how many shops and countries sell it and how far the price
of the SAME product spreads between shops. Aggregates only — no shop names, no single-shop prices.

Usage: RATES='{"PLN":4.45,...}' python3 brand_index.py OUT_DIR niche=db:market [niche=db:market ...]
Writes OUT_DIR/index.json (brands) and OUT_DIR/index.html (the page, from brand_index_page.html).
"""
import json, os, statistics as st, sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brandmatch as B
import pet_index as P

NICHE_LABEL = {"petfood": "Pet food", "cosmetics": "Beauty", "kbeauty": "Beauty", "perfume": "Perfume",
               "chocolate": "Chocolate", "tea": "Tea", "supplements": "Supplements", "pharmacy-otc": "Pharmacy",
               "baby": "Baby", "toys": "Toys", "cards": "Trading cards", "sneakers": "Sneakers", "gadgets": "Gadgets",
               "sports-nutrition": "Sports nutrition", "printer-ink": "Printer ink", "contact-lenses": "Contact lenses",
               "pet-health": "Pet health", "cheese": "Cheese", "coffee-capsules": "Coffee capsules",
               "olive-oil": "Olive oil", "balcony-solar": "Balcony solar"}
MIN_SHOPS = 3


def build(groups):
    """groups: {niche: [db:market, ...]}"""
    brands = {}
    for niche, pairs in groups.items():
        rows = P.load(pairs)                      # currency at ECB rate, brand from title when missing
        by_brand = defaultdict(list)
        for r in rows:
            by_brand[r[0]].append(r)
        clusters = defaultdict(list)
        for cl in B.cluster(rows):
            for part in P.refine(cl):
                clusters[part[0][0]].append(part)
        for b, rs in by_brand.items():
            shops = {r[1] for r in rs}
            if len(shops) < MIN_SHOPS or len(b) < 2:
                continue
            gaps, best_ex = [], None
            for cl in clusters.get(b, []):
                low = {}
                for r in cl:
                    low[r[1]] = min(r[7], low.get(r[1], 1e12))
                if len(low) < 2:
                    continue
                lo, hi = min(low.values()), max(low.values())
                if hi / lo >= 3:
                    continue                       # almost surely a size mismatch
                gaps.append(hi / lo - 1)
                if best_ex is None or len(low) > best_ex[0]:
                    names = [r[9] for r in cl if r[9]]
                    if names:
                        sz = Counter(r[4] for r in cl if r[4]).most_common(1)
                        cc_of = {r[1]: r[2] for r in cl}
                        lo_u = min(low, key=low.get)
                        hi_u = max(low, key=low.get)
                        best_ex = (len(low), {
                            "product": P.label(Counter(names).most_common(1)[0][0], P.human_size(sz[0][0]) if sz else ""),
                            "shops": len(low), "low_eur": round(lo, 2), "high_eur": round(hi, 2),
                            "low_country": cc_of[lo_u], "high_country": cc_of[hi_u]})
            disc = sum(1 for r in rs if r[8] and r[8] > r[7])
            entry = {
                "brand": P.NAMES.get(b, b.title()),
                "niche": NICHE_LABEL.get(niche, niche.title()),
                "shops": len(shops),
                "countries": sorted({r[2] for r in rs if r[2] in P.ALL}),
                "offers": len(rs),
                "products_compared": len(gaps),
                "typical_gap_pct": round(st.median(gaps) * 100) if len(gaps) >= 3 else None,
                "share_gap_over_20_pct": round(sum(g > 0.2 for g in gaps) / len(gaps) * 100) if len(gaps) >= 3 else None,
                "on_sale_pct": round(disc / len(rs) * 100),
                "example": best_ex[1] if best_ex and len(gaps) >= 1 else None,
            }
            key = b                                  # one entry per brand: the niche where most shops sell it
            if key not in brands or brands[key]["shops"] < entry["shops"]:
                brands[key] = entry
    out = sorted(brands.values(), key=lambda e: (-e["shops"], -e["offers"]))
    return {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "brands": out,
            "shops_total": None, "min_shops": MIN_SHOPS}


def main():
    out, args = sys.argv[1], sys.argv[2:]
    groups = defaultdict(list)
    for a in args:
        niche, pair = a.split("=", 1)
        groups[niche].append(pair)
    os.makedirs(out, exist_ok=True)
    data = build(groups)
    with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    page = os.path.join(os.path.dirname(os.path.abspath(__file__)), "brand_index_page.html")
    if os.path.exists(page):
        with open(page, encoding="utf-8") as f:
            html = f.read().replace("__UPDATED__", data["updated"]).replace("__COUNT__", str(len(data["brands"])))
        with open(os.path.join(out, "index.html"), "w", encoding="utf-8") as f:
            f.write(html)
    print(json.dumps({"brands": len(data["brands"]), "with_gap": sum(1 for b in data["brands"] if b["typical_gap_pct"] is not None)}))


if __name__ == "__main__":
    main()
