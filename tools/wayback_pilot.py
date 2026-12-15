"""Pilot: how much price history for our products exists in the Internet Archive (Wayback Machine).

Decision 15.12.2026 (Eduard: "Делай парралельно"): free pilot on one niche (pet food DE, FR) before any wider use.
Reads the latest history CSV of each niche, samples product URLs per store, asks the public CDX index
for 200-OK captures in 2025-01..2026-11 (one per month), and reads the price from a few captures
(JSON-LD offers.price / product:price:amount) to check that archived prices are usable.
Polite: one request at a time, ~1 s apart, identified user agent. Output: markdown + CSV.

usage: python wayback_pilot.py DATA_DIR OUT_DIR niche [niche ...]
"""
import csv, glob, gzip, json, os, random, re, statistics, sys, time, urllib.parse, urllib.request
from collections import defaultdict

csv.field_size_limit(10**9)
UA = {"User-Agent": "EUPriceIndexBot/1.0 (+https://eupriceindex.com/bot/; partners@eupriceindex.com) wayback-pilot"}
PER_STORE = int(os.environ.get("PER_STORE", "25"))
READ_PER_STORE = int(os.environ.get("READ_PER_STORE", "4"))
FROM, TO = "20250101", "20261130"


def get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            err = e
            time.sleep(5 * (i + 1))
    raise err


def latest_csv(data, niche):
    fs = glob.glob(f"{data}/history/{niche}/*.csv.gz")
    fs.sort(key=lambda p: re.sub(r"^backfill-", "", os.path.basename(p)))
    return fs[-1] if fs else None


def product_url(r):
    h = (r.get("handle") or "").strip()
    if h.startswith("http"):
        return h.split("#")[0]
    base = (r.get("store_url") or "").rstrip("/")
    return f"{base}/products/{h}" if base and h else None


def price_from_html(html):
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            js = json.loads(m.group(1).strip())
        except Exception:
            continue
        stack = [js]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack += x
            elif isinstance(x, dict):
                for k in ("price", "lowPrice"):
                    if k in x and str(x[k]).replace(".", "", 1).replace(",", "", 1).isdigit():
                        return float(str(x[k]).replace(",", "."))
                stack += [v for v in x.values() if isinstance(v, (dict, list))]
    m = re.search(r'(?:product:price:amount|og:price:amount)"\s+content="([\d.,]+)"', html)
    if m:
        return float(m.group(1).replace(",", "."))
    return None


def main():
    data, out, niches = sys.argv[1], sys.argv[2], sys.argv[3:]
    os.makedirs(out, exist_ok=True)
    random.seed(15)
    rows_out, summary = [], []
    for niche in niches:
        f = latest_csv(data, niche)
        if not f:
            continue
        by_store = defaultdict(dict)
        with gzip.open(f, "rt", errors="ignore") as fh:
            for r in csv.DictReader(fh):
                u = product_url(r)
                if u:
                    by_store[r.get("store", "?")].setdefault(u, r.get("price"))
        for store, urls in sorted(by_store.items()):
            sample = random.sample(sorted(urls), min(PER_STORE, len(urls)))
            covered, months, read_ok, read_try, diffs = 0, [], 0, 0, []
            for u in sample:
                q = "https://web.archive.org/cdx/search/cdx?" + urllib.parse.urlencode({
                    "url": u, "from": FROM, "to": TO, "filter": "statuscode:200",
                    "collapse": "timestamp:6", "output": "json", "fl": "timestamp,original"})
                try:
                    js = json.loads(get(q) or "[]")
                except Exception:
                    js = []
                caps = js[1:] if js else []
                time.sleep(1.0)
                if caps:
                    covered += 1
                    months.append(len(caps))
                price = None
                if caps and read_try < READ_PER_STORE:
                    read_try += 1
                    ts, orig = caps[0]
                    try:
                        price = price_from_html(get(f"https://web.archive.org/web/{ts}id_/{orig}"))
                    except Exception:
                        price = None
                    time.sleep(1.0)
                    if price:
                        read_ok += 1
                        try:
                            now = float(urls[u])
                            if now > 0:
                                diffs.append(round(100 * (now - price) / price, 1))
                        except Exception:
                            pass
                rows_out.append([niche, store, u, len(caps), caps[0][0] if caps else "", price or "", urls[u]])
            summary.append([niche, store, len(urls), len(sample), covered,
                            round(statistics.mean(months), 1) if months else 0, f"{read_ok}/{read_try}",
                            statistics.median(diffs) if diffs else ""])
            print(summary[-1], flush=True)
    day = time.strftime("%Y-%m-%d")
    with open(f"{out}/{day}.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["niche", "store", "url", "months_with_capture", "first_capture", "archived_price", "price_now"])
        w.writerows(rows_out)
    tot_s = sum(s[3] for s in summary); tot_c = sum(s[4] for s in summary)
    lines = [f"# Wayback pilot — {day}", "",
             f"Niches: {', '.join(niches)}. Period {FROM}–{TO}, one capture per month counted.", "",
             f"**Products with at least one archived copy: {tot_c} of {tot_s} sampled ({round(100*tot_c/max(tot_s,1))}%).**", "",
             "| Niche | Store | Products | Sampled | With archive | Avg months | Price read | Median change archive→now % |",
             "|---|---|---|---|---|---|---|---|"]
    lines += ["| " + " | ".join(str(x) for x in s) + " |" for s in summary]
    lines += ["", "Internal file (store names) — not for publication."]
    open(f"{out}/{day}.md", "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
