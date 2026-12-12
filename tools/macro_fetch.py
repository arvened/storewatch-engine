"""External factors for the monthly EU price review (free, official sources).

- Eurostat HICP (prc_hicp_minr): annual rate of change by category and country.
- IMF primary commodity prices via FRED: cocoa, coffee arabica, coffee robusta (USD, monthly).
Writes OUT_DIR/hicp.csv and OUT_DIR/commodities.csv.
"""
import csv, io, itertools, json, os, sys, urllib.request

GEOS = ["EA", "DE", "FR", "IT", "ES", "PL", "NL", "BE", "AT", "CZ", "SE", "DK", "LT"]
CODES = {"CP09322": "Products for pets", "CP1312": "Personal care products", "CP131": "Personal care",
         "CP01185": "Chocolate and cocoa products", "CP0122": "Coffee", "CP0123": "Tea",
         "CP0114": "Milk, cheese and eggs", "CP00": "All items"}
FRED = {"PCOCOUSDM": "Cocoa (USD/t)", "PCOFFOTMUSDM": "Coffee arabica (US cents/lb)",
        "PCOFFROBUSDM": "Coffee robusta (US cents/lb)"}
UA = {"User-Agent": "EUPriceIndexBot/1.0 (+https://eupriceindex.com/bot/)"}


def get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode()


def hicp():
    q = "&".join([f"geo={g}" for g in GEOS] + [f"coicop18={c}" for c in CODES])
    url = ("https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/prc_hicp_minr"
           f"?format=JSON&unit=RCH_A&sinceTimePeriod=2025-01&{q}")
    d = json.loads(get(url))
    dims = d["id"]
    cats = {k: sorted(d["dimension"][k]["category"]["index"].items(), key=lambda x: x[1]) for k in dims}
    sizes = d["size"]
    rows = []
    for combo in itertools.product(*[range(s) for s in sizes]):
        flat = 0
        for i, c in enumerate(combo):
            flat = flat * sizes[i] + c
        v = d["value"].get(str(flat))
        if v is None:
            continue
        lab = {k: cats[k][combo[i]][0] for i, k in enumerate(dims)}
        code = lab.get("coicop18") or lab.get("coicop")
        rows.append({"code": code, "label": CODES.get(code, code), "geo": lab["geo"], "period": lab["time"], "rate": v})
    return rows


def commodities():
    rows = []
    for sid, lab in FRED.items():
        txt = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd=2023-01-01")
        for r in csv.DictReader(io.StringIO(txt)):
            date = r.get("observation_date") or r.get("DATE")
            val = r.get(sid)
            if val and val != ".":
                rows.append({"series": sid, "label": lab, "month": date[:7], "value": float(val)})
    return rows


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    for name, fn in (("hicp", hicp), ("commodities", commodities)):
        try:
            rows = fn()
        except Exception as e:                      # one source down must not lose the other
            print(f"::warning::{name}: {e}")
            continue
        with open(os.path.join(out, f"{name}.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print(name, len(rows), "rows; latest", max(r.get("period") or r.get("month") for r in rows))


if __name__ == "__main__":
    main()
