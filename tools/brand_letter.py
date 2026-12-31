"""Weekly letter to ONE brand, filled from the template - CLOSED drafts (Eduard, 26.12.2026: «Да, запускай»).

Nothing is sent from here. The letters are files in the private data repo; Eduard opens a draft and sends it himself.
Shop names appear only inside these closed letters and in the Telegram note to Eduard, never on a page.

Usage:
  python3 tools/brand_letter.py DATA_DIR OUT_DIR [--day YYYY-MM-DD] [--brands brand-letters/brands.csv] [--only "COSRX,TRIXIE"]
Writes OUT_DIR/<slug>.md (internal notes in Russian on top, the English letter below), OUT_DIR/summary.json and
OUT_DIR/telegram.txt (per brand: subject + 2-3 "out of stock" links to check by phone). Prints one JSON line (counts).

Brand list (CSV, private data repo): brand,niche,market,niches,status,note
  market   EU Price Index | Precivista
  niches   history folders, space separated (kbeauty / pet-de pet-fr ...); Precivista folders are read under us/history/
  status   active | no | paused  - only "active" gets a letter ("no" = the brand answered "no", never written again)

Numbers (template-weekly-brand.md):
  1 average price  - same listings (shop + product + variant) on the last full day and ~7 days before; mean change, %.
                     Changes beyond +-50% are left out (reading faults, pack swaps). Shown only with 20+ listings.
  2 promotion      - listings with an old price above the price on the last full day; average discount.
                     Old prices 80%+ above the price are left out. Shown only with 20+ listings.
  3 empty shelves  - out of stock on the shop's last two full days, after being in stock earlier in the window.
Rules carried over from the checks of 21-25.12.2026:
  - a day counts for a shop only when it read 85%+ of its usual rows and 70%+ of its usual rows of the brand;
  - shops that copy one price list (koreanbeauty.*, koreanskincare.*, jkbeauty.*, dermaspace.*) count once;
  - futterhaus.de ("0" = only in the shop) and happyzoo.fr (stock flag not reliable) never count as empty shelves;
    tiierisch.de is listed apart, for Eduard only; shops that never show "out of stock" are left out of empty shelves;
  - brand only from the brand field (vendor), never from a word in another product's title;
  - same product by country: one barcode, in stock, euro countries, 2+ countries and 3+ shops, price within 0.5-2x
    of the product's median, multipacks left out.
"""
import argparse, csv, gzip, json, os, re, statistics as st, sys, unicodedata
from collections import Counter, defaultdict
from datetime import date, timedelta

csv.field_size_limit(10 ** 9)

WINDOW = 21                       # days of history read
FULL_ROWS, FULL_BRAND = 0.85, 0.7
MIN_LISTINGS = 20
MAX_MOVE = 0.5
MAX_DEPTH = 80.0
STALE = 2                         # a shop whose last full day is older than this is not used for "now"
SKIP_SHOPS = ("ebay.", "beautygram.gr", "piensoprofine.es")
BAD_TITLES = ("miscota.fr", "miscota.es")                  # product names read as "Accueil" / "Inicio"
NO_OOS = ("futterhaus.de", "happyzoo.fr")
APART = ("tiierisch.de",)
CHAINS = {"koreanbeauty": "koreanbeauty.*", "koreanskincare": "koreanskincare.*", "korean-skincare": "koreanskincare.*",
          "jkbeauty": "jkbeauty.*", "dermaspace": "dermaspace.*"}
EURO = {"DE", "FR", "IT", "ES", "BE", "NL", "AT", "PT", "IE", "FI", "GR", "LT", "LV", "EE", "SK", "SI", "LU", "HR", "MT", "CY"}
MULTI = re.compile(r"\b\d+\s*[x×]\s*\d|\d+er[ -]?(pack|set)|\bset\b|\bbundle\b|\bduo\b|sparpaket|fai scorta|\blot de\b|\blote de\b|\bpack de\b|jumbopack")
INDEX = {"EU Price Index": ("EU Price Index", "eupriceindex.com", "EUR"),
         "Precivista": ("Precivista", "precivista.com", "USD")}
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()).strip()


def host(url):
    return re.sub(r"^https?://(www\.)?", "", (url or "").lower()).split("/")[0]


def source(url):
    h = host(url)
    return CHAINS.get(h.split(".")[0], h)


def fnum(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def gtin(s):
    d = re.sub(r"\D", "", s or "")
    return d.zfill(14) if len(d) in (8, 12, 13, 14) and set(d) != {"0"} else ""


def link(store_url, handle):
    if handle.startswith("http"):
        return handle
    return f"{store_url.rstrip('/')}/products/{handle}" if handle else store_url


def is_brand(row, b):
    v = norm(row.get("vendor"))
    return bool(v) and (" " + b + " ") in (" " + v + " ")


def countries(data, niches, sub):
    """store url -> country from the store files ("url | Name (DE)"); niche id -> the niche's country ("cc")."""
    cc = {}
    reg = os.path.join(data, sub, "niches.json")
    files = []
    try:
        with open(reg, encoding="utf-8") as fh:
            reg_list = json.load(fh)["niches"]
        for n in reg_list:
            if n.get("id") in niches:
                cc["niche:" + n["id"]] = (n.get("cc") or "").upper()
                if n.get("stores"):
                    files.append(os.path.join(data, n["stores"]))
    except (OSError, ValueError, KeyError):
        pass
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            for line in lines:
                m = re.match(r"\s*#?\s*(https?://\S+)\s*\|.*\((\w\w)\)", line)
                if m:
                    cc[host(m.group(1))] = m.group(2).upper()
        except OSError:
            continue
    return cc


def country(url, cc, niche=""):
    """store file -> address ending (.de) -> the niche's country (wanimo.com in pet-fr is FR) -> '?'."""
    h = host(url)
    if h in cc:
        return cc[h]
    t = h.rsplit(".", 1)[-1].upper()
    if len(t) == 2 and t not in ("EU", "IO", "CO", "ME", "TV"):
        return {"UK": "GB"}.get(t, t)
    n = cc.get("niche:" + niche, "")
    return n if len(n) == 2 and n != "EU" else "?"


def day_label(d):
    return f"{d.day} {MONTHS[d.month - 1]}"


def week_label(day):
    a = day - timedelta(days=6)
    if a.month == day.month:
        return f"{a.day}–{day.day} {MONTHS[day.month - 1]}"
    return f"{day_label(a)} – {day_label(day)}"


def load(data, brand, niches, sub, day):
    """-> per store: {"days": {day: rows}, "brand": {day: {key: rec}}}."""
    b = norm(brand)
    lo = day - timedelta(days=WINDOW - 1)
    stores = defaultdict(lambda: {"days": Counter(), "brand": defaultdict(dict), "niche": ""})
    read = []
    for nid in niches:
        d = os.path.join(data, sub, "history", nid) if sub else os.path.join(data, "history", nid)
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            try:
                fd = date.fromisoformat(f[:10])
            except ValueError:
                continue                                    # backfill files: older than the window anyway
            if not lo <= fd <= day:
                continue
            read.append(f"{nid}/{f[:10]}")
            with gzip.open(os.path.join(d, f), "rt", encoding="utf-8", errors="replace") as fh:
                for r in csv.DictReader(fh):
                    url = r.get("store_url") or ""
                    if not url or any(x in url for x in SKIP_SHOPS):
                        continue
                    s = stores[url]
                    s["niche"] = s["niche"] or nid
                    s["days"][fd] += 1
                    if not is_brand(r, b):
                        continue
                    key = (r.get("handle") or "", r.get("variant_title") or "")
                    vt = r.get("variant_title") or ""
                    title = (r.get("product_title") or "").strip()
                    s["brand"][fd][key] = {
                        "in": (r.get("available") or "") == "1",
                        "price": fnum(r.get("price")),
                        "was": fnum(r.get("compare_at_price")),
                        "title": title[:110],
                        "variant": "" if vt in ("", "Default Title") else vt[:60],
                        "multi": bool(MULTI.search(norm(title + " " + vt))),
                        "gtin": gtin(r.get("gtin")),
                        "link": link(url, r.get("handle") or ""),
                    }
    return {u: s for u, s in stores.items() if s["brand"]}, read


def full_days(s):
    if not s["days"]:
        return []
    med = st.median(s["days"].values())
    full = sorted(d for d, n in s["days"].items() if n >= FULL_ROWS * med)
    bmed = st.median([len(s["brand"].get(d, {})) for d in full]) if full else 0
    return [d for d in full if bmed and len(s["brand"].get(d, {})) >= FULL_BRAND * bmed]


def name(rec):
    return rec["title"] + (f" ({rec['variant']})" if rec["variant"] and norm(rec["variant"]) not in norm(rec["title"]) else "")


def brand_week(data, brand, niches, market, day):
    sub = "us" if market == "Precivista" else ""
    stores, read = load(data, brand, niches, sub, day)
    cc = countries(data, niches, sub)
    out = {"brand": brand, "market": market, "day": day.isoformat(), "files_read": len(read), "sources": 0, "listings": 0,
           "price": None, "promo": None, "countries": Counter(), "read": [], "oos": [], "oos_apart": [], "restocked": [], "removed": [], "added": [],
           "gaps": None, "left_out": {"few_days": [], "stale": [], "never_out": [], "no_oos_flag": [], "bad_titles": []},
           "by_host": {}}
    seen = set()
    moves, promo_n, promo_d, now_n = {}, 0, [], 0
    latest = []                                             # (country, source, host, rec) on the last full day
    for url in sorted(stores, key=lambda u: (source(u) != host(u), u)):   # a chain's own name sorts after single shops
        s, h = stores[url], host(url)
        if any(h.endswith(x) for x in BAD_TITLES):
            out["left_out"]["bad_titles"].append(h)
            continue
        days = full_days(s)
        if len(days) < 5:
            out["left_out"]["few_days"].append(h)
            continue
        last = days[-1]
        if (day - last).days > STALE:
            out["left_out"]["stale"].append(h)
            continue
        src = source(url)
        if src in seen:
            continue                                        # a copy of a price list already counted
        seen.add(src)
        now = s["brand"][last]
        out["listings"] += len(now)
        out["by_host"][h] = out["by_host"].get(h, 0) + len(now)
        # 1. average price: same listing ~7 days before (6-8 days back, nearest to 7)
        back = [d for d in days if 6 <= (last - d).days <= 8]
        cty = country(url, cc, s["niche"])
        out["countries"][cty] += len(now)
        out["read"].append(last.isoformat())
        if back:
            old = s["brand"][min(back, key=lambda d: abs((last - d).days - 7))]
            ms = []
            for k, r in now.items():
                o = old.get(k)
                if o and o["price"] and r["price"]:
                    m = r["price"] / o["price"] - 1
                    if abs(m) <= MAX_MOVE:
                        ms.append(m)
            if ms:
                moves[(src, cty)] = ms
        # 2. promotion
        for r in now.values():
            if not r["price"]:
                continue
            now_n += 1
            if r["was"] and r["was"] > r["price"]:
                depth = 100 * (1 - r["price"] / r["was"])
                if depth <= MAX_DEPTH:
                    promo_n += 1
                    promo_d.append(depth)
        # 3. empty shelves
        ever_out = any(not r["in"] for d in days for r in s["brand"][d].values())
        flagless = not ever_out and len(now) >= MIN_LISTINGS
        for r in now.values():
            if r["in"] and r["price"]:
                latest.append((cty, src, h, r))
        if any(h.endswith(x) for x in NO_OOS):
            out["left_out"]["no_oos_flag"].append(h)
            continue
        if flagless:
            out["left_out"]["never_out"].append(h)
            continue
        apart = any(h.endswith(x) for x in APART)
        for k, r in now.items():
            seq = [(d, s["brand"][d].get(k)) for d in days]
            # back in stock during the last 7 days after 2+ empty full days (in stock before and after)
            i = 1
            while i < len(seq):
                if seq[i][1] is not None and not seq[i][1]["in"] and seq[i - 1][1] is not None and seq[i - 1][1]["in"]:
                    j = i
                    while j + 1 < len(seq) and seq[j + 1][1] is not None and not seq[j + 1][1]["in"]:
                        j += 1
                    if (j + 1 < len(seq) and seq[j + 1][1] is not None and seq[j + 1][1]["in"] and j - i + 1 >= 2
                            and (last - seq[j + 1][0]).days < 7):
                        out["restocked"].append({"product": name(r), "shop": src, "country": cty,
                                                 "days": (seq[j + 1][0] - seq[i][0]).days})
                    i = j + 1
                else:
                    i += 1
            if r["in"]:
                continue
            if len(seq) < 2 or seq[-2][1] is None or seq[-2][1]["in"]:
                continue                                    # one empty night is not an empty shelf
            i = len(seq) - 1
            while i >= 0 and seq[i][1] is not None and not seq[i][1]["in"]:
                i -= 1
            if i < 0 or seq[i][1] is None:
                continue                                    # never seen in stock in the window
            since = seq[i + 1][0]
            item = {"product": name(r), "shop": src, "host": h, "country": cty, "since": since.isoformat(),
                    "days": (last - since).days + 1, "link": r["link"], "gtin": r["gtin"]}
            (out["oos_apart"] if apart else out["oos"]).append(item)
        # range changes, by product (handle): removed / added during the last 7 days
        prods = defaultdict(dict)
        for d in days:
            for (hd, _), r in s["brand"][d].items():
                prods[hd].setdefault(d, r)
        g_by = {d: {r["gtin"] for r in s["brand"][d].values() if r["gtin"]} for d in days}
        t_by = {d: {norm(r["title"]) for r in s["brand"][d].values()} for d in days}
        for hd, pd in prods.items():
            pres = [d in pd for d in days]
            first = pres.index(True)
            lastp = len(pres) - 1 - pres[::-1].index(True)
            r0, r1 = pd[days[first]], pd[days[lastp]]
            if lastp <= len(pres) - 3 and sum(pres) >= 3 and all(pres[first:lastp + 1]) and (last - days[lastp + 1]).days < 7:
                later_g = set().union(*[g_by[d] for d in days[lastp + 1:]])
                later_t = set().union(*[t_by[d] for d in days[lastp + 1:]])
                if not ({r1["gtin"]} - {""} & later_g) and norm(r1["title"]) not in later_t:
                    out["removed"].append({"product": r1["title"], "shop": src, "country": cty, "from": days[lastp + 1].isoformat()})
            if first >= 3 and all(pres[first:]) and len(pres) - first >= 2 and (last - days[first]).days < 7:
                early_g = set().union(*[g_by[d] for d in days[:first]])
                early_t = set().union(*[t_by[d] for d in days[:first]])
                if not ({r0["gtin"]} - {""} & early_g) and norm(r0["title"]) not in early_t:
                    out["added"].append({"product": r0["title"], "shop": src, "country": cty, "from": days[first].isoformat()})
    out["sources"] = len(seen)
    # every shop counts once (one shop's sale on 70 listings must not look like the whole market)
    per = {k: st.mean(v) for k, v in moves.items() if len(v) >= 3}
    n = sum(len(moves[k]) for k in per)
    if n >= MIN_LISTINGS and per:
        out["price"] = {"change_pct": round(100 * st.mean(per.values()), 1), "listings": n, "shops": len(per)}
        big = sorted(((k, v) for k, v in per.items() if abs(v) >= 0.05 and len(moves[k]) >= 5), key=lambda t: -abs(t[1]) * len(moves[t[0]]))
        out["price"]["movers"] = [{"shop": k[0], "country": k[1], "change_pct": round(100 * v, 1), "listings": len(moves[k])}
                                  for k, v in big[:3]]
    if now_n >= MIN_LISTINGS:
        out["promo"] = {"share_pct": round(100 * promo_n / now_n), "depth_pct": round(st.mean(promo_d)) if promo_d else 0,
                        "listings": now_n}
    if market == "EU Price Index":
        out["gaps"] = gaps(latest)
    out["oos"].sort(key=lambda x: (-x["days"], x["product"]))
    out["oos_apart"].sort(key=lambda x: (-x["days"], x["product"]))
    return out


def gaps(latest):
    by = defaultdict(list)
    for cty, src, h, r in latest:
        if cty not in EURO or not r["gtin"] or r.get("multi") or MULTI.search(norm(r["title"] + " " + r["variant"])):
            continue
        by[r["gtin"]].append((r["price"], cty, src, h, name(r)))
    res = []
    for g, vs in by.items():
        m = st.median(p for p, *_ in vs)
        vs = [v for v in vs if 0.5 * m <= v[0] <= 2 * m]
        if len({v[1] for v in vs}) < 2 or len({v[2] for v in vs}) < 3:
            continue
        lo = min(vs)
        hi = max((v for v in vs if v[1] != lo[1]), default=None)
        if hi:
            res.append({"gap_pct": round(100 * (hi[0] / lo[0] - 1)), "product": lo[4],
                        "low": {"price": lo[0], "country": lo[1], "shop": lo[3]},
                        "high": {"price": hi[0], "country": hi[1], "shop": hi[3]}})
    if not res:
        return None
    res.sort(key=lambda x: -x["gap_pct"])
    return {"products": len(res), "median_pct": round(st.median(x["gap_pct"] for x in res)), "top": res[:2]}


def pct(x):
    return f"{'+' if x > 0 else ''}{x:.1f}%".replace("+0.0%", "0.0%").replace("-0.0%", "0.0%")


def money(p, cur):
    return f"{p:.2f} €" if cur == "EUR" else f"{p:.2f} {cur}"


def letter(w):
    idx, site, cur = INDEX.get(w["market"], INDEX["EU Price Index"])
    day = date.fromisoformat(w["day"])
    week = week_label(day)
    oos = w["oos"]
    oos7 = sum(1 for x in oos if x["days"] >= 7)
    where = "EU online shops" if w["market"] == "EU Price Index" else "online shops"
    subj = f"{w['brand']} in {where}, week of {week}: {len(oos)} empty shelves"
    if w["price"]:
        subj += f", average price {pct(w['price']['change_pct'])}"
    L = [f"Subject: {subj}", "", f"Hello {w['brand']} team,", "",
         f"Every night {idx} reads public prices and stock status in online shops. This week for {w['brand']}: "
         f"{w['sources']} shops and shop groups, {w['listings']} listings (shops that copy one price list are counted once).", "",
         "**This week in numbers**"]
    if w["price"]:
        L.append(f"- Average price: {pct(w['price']['change_pct'])} vs last week (same {w['price']['listings']} listings, "
                 f"each of {w['price']['shops']} shops counted equally)")
    if w["promo"]:
        L.append(f"- On promotion: {w['promo']['share_pct']}% of listings, average discount {w['promo']['depth_pct']}%")
    L += [f"- Empty shelves: {len(oos)} listings out of stock 2+ nights, {oos7} of them for 7+ days", ""]
    L.append("**1. Empty shelves** (out of stock 2+ nights in a row)")
    if oos:
        for x in group(oos)[:5]:
            L.append(f"- {x}")
    else:
        L.append("- No listing has been out of stock for two nights in a row.")
    if w["restocked"]:
        ds = [x["days"] for x in w["restocked"]]
        L.append(f"- Back in stock this week: {len(ds)} listings, typical time out of stock {round(st.median(ds))} days.")
    L += ["", "**2. Range changes**"]
    if w["removed"] or w["added"]:
        if w["removed"]:
            L.append("- Removed: " + "; ".join(f"{x['product']} at {x['shop']} ({x['country']}, {day_label(date.fromisoformat(x['from']))})"
                                              for x in w["removed"][:4]) + (f"; and {len(w['removed']) - 4} more" if len(w["removed"]) > 4 else "") + ".")
        if w["added"]:
            L.append("- Added: " + "; ".join(f"{x['product']} at {x['shop']} ({x['country']}, {day_label(date.fromisoformat(x['from']))})"
                                            for x in w["added"][:4]) + (f"; and {len(w['added']) - 4} more" if len(w["added"]) > 4 else "") + ".")
    else:
        L.append("- No products removed or added this week.")
    g = w["gaps"]
    if g:
        L += ["", "**3. Same product, different price by country** (same barcode, in stock, 3+ shops; shelf prices incl. local VAT, "
                  f"{read_label(w)})",
              f"{g['products']} {w['brand']} products are sold in 2+ euro countries; median gap {g['median_pct']}%."]
        for x in g["top"]:
            L.append(f"- {x['product']}: {x['low']['shop']} ({x['low']['country']}) {money(x['low']['price'], cur)} vs "
                     f"{x['high']['shop']} ({x['high']['country']}) {money(x['high']['price'], cur)}, +{x['gap_pct']}%.")
    facts = notice(w)
    if facts:
        L += ["", f"**{4 if g else 3}. Worth noticing this week**"] + [f"- {f}" for f in facts]
    L += ["", trust(w)]
    if w["market"] == "EU Price Index":
        # Decision 28.12.2026 (Eduard: «Да, передай»): checked against eupriceindex.com/brands/ - first report free,
        # within 2 working days, plans per month with the price on the site. Precivista has no site yet: left out.
        L += ["", "**What makes us different**",
              "- Nothing to set up. Just send your brand name. We match your products by barcode, including in shops you "
              "may not know about.",
              "- A ready picture, not a tool. Every week you get a report on where and at what price your brand is sold in "
              "our EU countries.",
              "- Open terms. The price is on our website, billing is monthly, and the first report is free."]
    L += ["", "The index takes this routine off your hands: you get a ready picture of the market and decide what to do with "
              "price and stock. If this weekly view is useful, just reply and I will send the next one.", "",
          'If this is not relevant for you, reply "no" and I will not write again.', "", "Best regards,", "Eduard",
          f"{idx} · {site}", "",
          "Data: public shelf data only (prices, stock status, listings as shown to any visitor). We do not use your sales, "
          f"costs or any internal data. How we collect: https://{site}/bot/"]
    return subj, "\n".join(L)


COUNTRY = {"DE": "Germany", "FR": "France", "IT": "Italy", "ES": "Spain", "NL": "the Netherlands", "BE": "Belgium",
           "AT": "Austria", "PT": "Portugal", "IE": "Ireland", "FI": "Finland", "GR": "Greece", "LT": "Lithuania",
           "LV": "Latvia", "EE": "Estonia", "SK": "Slovakia", "SI": "Slovenia", "LU": "Luxembourg", "HR": "Croatia",
           "PL": "Poland", "CZ": "Czechia", "SE": "Sweden", "DK": "Denmark", "RO": "Romania", "HU": "Hungary",
           "BG": "Bulgaria", "MT": "Malta", "CY": "Cyprus", "GB": "the UK", "US": "the USA", "CA": "Canada",
           "MX": "Mexico", "BR": "Brazil", "CL": "Chile", "CO": "Colombia"}


def countries_label(w, top=5):
    """'Germany, France and Denmark' / 'Germany, ... and 4 more countries' - countries with listings this week."""
    cs = [COUNTRY.get(c, c) for c, _ in sorted(w.get("countries", {}).items(), key=lambda t: (-t[1], t[0])) if c != "?"]
    if not cs:
        return ""
    if len(cs) <= top:
        return cs[0] if len(cs) == 1 else ", ".join(cs[:-1]) + " and " + cs[-1]
    return ", ".join(cs[:top]) + f" and {len(cs) - top} more countries"


def read_label(w):
    ds = sorted(set(w.get("read") or [w["day"]]))
    a, b = date.fromisoformat(ds[0]), date.fromisoformat(ds[-1])
    return f"read on {day_label(b)}" if a == b else f"read between {day_label(a)} and {day_label(b)}"


def trust(w):
    """Decision 26.12.2026 (Eduard: «Да, добавить»), every part checked against what the engine does:
    the countries come from this brand's listings; each line names the shop and the dates are given; the empty-shelf
    clause appears only when the robot really opened them again (tools/shelf_check.py); zero prices and partly read
    shop days are left out by this script. Price jumps are only flagged in the history, not held back, so no word on them."""
    where = countries_label(w)
    sc = w.get("shelf_check") or {}
    parts = ["each product listed names its shop", f"prices are as {read_label(w)}"]
    if sc.get("checked"):
        if sc["checked"] >= sc.get("after", 0):
            parts.append("the empty shelves were opened once more before this letter")
        else:
            parts.append(f"{sc['checked']} of the empty shelves were opened once more before this letter")
    parts.append("zero prices and incomplete shop readings are kept out of the numbers")
    body = ", ".join(parts[:-1]) + ", and " + parts[-1]
    return ("Your assistant can quickly put together a general overview. We bring a weekly snapshot you can check"
            + (f", from online shops in {where}" if where else "") + f": {body}. With this list you can go to your distributor.")


def group(oos):
    """One line per product: 'Name: out at shop (CC) since 21 Dec, at shop2 (CC) since 12 Dec.'"""
    by = defaultdict(list)
    for x in oos:
        by[x["product"]].append(x)
    lines = []
    for p, xs in sorted(by.items(), key=lambda t: (-len(t[1]), -max(x["days"] for x in t[1]), t[0])):
        where = ", at ".join(f"{x['shop']} ({x['country']}) since {day_label(date.fromisoformat(x['since']))}" for x in xs[:3])
        more = f", and {len(xs) - 3} more shops" if len(xs) > 3 else ""
        lines.append(f"{p}: out at {where}{more}.")
    return lines


def notice(w):
    facts = []
    by = defaultdict(set)
    for x in w["oos"]:
        by[x["product"]].add(x["country"])
    multi = sorted(((p, c) for p, c in by.items() if len(c) >= 2), key=lambda t: -len(t[1]))
    if multi:
        p, c = multi[0]
        facts.append(f"{p} is out of stock in {len(c)} countries at once ({', '.join(sorted(c))}).")
    if w["price"] and w["price"].get("movers"):
        x = w["price"]["movers"][0]
        facts.append(f"{x['shop']} ({x['country']}) changed the price of {x['listings']} {w['brand']} listings by "
                     f"{pct(x['change_pct'])} on average in one week.")
    elif w["price"] and abs(w["price"]["change_pct"]) >= 2:
        facts.append(f"The average price across shops moved {pct(w['price']['change_pct'])} in one week.")
    return facts[:2]


def notes_ru(w, subj):
    """Internal part for Eduard, in Russian: what to check before sending."""
    idx, site, _ = INDEX.get(w["market"], INDEX["EU Price Index"])
    lo = w["left_out"]
    L = [f"# ЧЕРНОВИК письма {w['brand']} — {w['day']} ({idx})",
         "ВНУТРЕННИЙ ФАЙЛ. Не отправлено. Отправляет только Эдуард. Названия магазинов — только в закрытом письме бренду.",
         "Решение 26.12.2026: «пустые полки» — бесплатный тизер в первом письме; если данные часто врут, раздел "
         "временно выключаем. С 26.12.2026 («Да, всё три») робот сам перепроверяет карточки перед письмом.", ""]
    sc = w.get("shelf_check")
    if sc:
        L.append("## Автопроверка пустых полок (робот открыл карточки ещё раз)")
        L.append(f"- Было {sc['before']}, в письме {sc['after']}. Проверено {sc['checked']}: подтверждено {sc['confirmed']}, "
                 f"снова в наличии {sc['in_stock']}, сомнительно {sc['suspect']} (блок, проверка «вы не робот», нет товара); "
                 f"не проверено {sc['skipped']}.")
        for an in sc["anomalies"]:
            L.append(f"- ⚠️ {an}")
        L.append("")
    L.append("## Выборочно проверить перед отправкой (с телефона)")
    for x in pick_links(w):
        L.append(f"- {x['product']} — {x['host']} ({x['country']}), пусто с {x['since']}: {x['link']}")
    if not w["oos"]:
        L.append("- Пустых полок нет, проверять нечего.")
    L += ["- Пересчитать на день отправки, если письмо уходит позже.",
          f"- Цифра «средняя цена»: {'посчитана' if w['price'] else 'не выводится (меньше 20 одинаковых карточек неделю назад)'}; "
          f"«скидки»: {'посчитаны' if w['promo'] else 'не выводятся'}."]
    if w["market"] == "Precivista":
        L.append(f"- Precivista: домен {site} ещё не куплен, почта Precivista не заведена — письмо не отправлять до этого.")
    if w["oos_apart"]:
        L.append(f"- tiierisch.de отдельно (в письмо не входит): {len(w['oos_apart'])} пустых карточек.")
    skipped = [f"{k}: {', '.join(sorted(set(v)))}" for k, v in lo.items() if v]
    if skipped:
        L.append("- Не учтены: " + "; ".join(skipped))
    L += ["", f"Прочитано файлов истории: {w['files_read']}.", "", "---", ""]
    return "\n".join(L)


def pick_links(w, n=3):
    """2-3 cards to check: longest out, different shops, single shops before chains."""
    out, shops = [], set()
    for x in sorted(w["oos"], key=lambda x: (x["shop"] != x["host"], -x["days"])):
        if x["host"] in shops:
            continue
        shops.add(x["host"])
        out.append(x)
        if len(out) == n:
            break
    return out


def slug(b):
    return re.sub(r"[^a-z0-9]+", "-", norm(b)).strip("-") or "brand"


def read_brands(path):
    with open(path, encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("brand") or "").strip() and not r["brand"].lstrip().startswith("#")]
    return [{k: (v or "").strip() for k, v in r.items()} for r in rows]


def latest_day(data, brands):
    days = []
    for b in brands:
        sub = "us" if b["market"] == "Precivista" else ""
        for nid in b["niches"].split():
            d = os.path.join(data, sub, "history", nid) if sub else os.path.join(data, "history", nid)
            if os.path.isdir(d):
                for f in os.listdir(d):
                    try:
                        days.append(date.fromisoformat(f[:10]))
                    except ValueError:
                        pass
    return max(days) if days else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("out")
    ap.add_argument("--day")
    ap.add_argument("--brands", default="brand-letters/brands.csv")
    ap.add_argument("--only", default="")
    ap.add_argument("--recheck", default="", help="brands whose empty shelves are opened again (comma list, * = all)")
    a = ap.parse_args(argv)
    path = a.brands if os.path.isabs(a.brands) else os.path.join(a.data, a.brands)
    if not os.path.exists(path):
        print(json.dumps({"brands": 0, "note": "no brand list"}))
        return 0
    brands = [b for b in read_brands(path) if b.get("status", "").lower() == "active" and b.get("niches")]
    only = {norm(x) for x in a.only.split(",") if x.strip()}
    if only:
        brands = [b for b in brands if norm(b["brand"]) in only]
    day = date.fromisoformat(a.day) if a.day else latest_day(a.data, brands)
    os.makedirs(a.out, exist_ok=True)
    summary, tg = [], []
    for b in brands:
        w = brand_week(a.data, b["brand"], b["niches"].split(), b.get("market") or "EU Price Index", day)
        rc = {norm(x) for x in a.recheck.split(",") if x.strip()}
        if w["oos"] and ("*" in a.recheck or norm(b["brand"]) in rc):
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import shelf_check
            shelf_check.apply(w, w["by_host"])
        subj, body = letter(w)
        with open(os.path.join(a.out, slug(b["brand"]) + ".md"), "w", encoding="utf-8") as f:
            f.write(notes_ru(w, subj) + body + "\n")
        summary.append({"brand": b["brand"], "subject": subj, "sources": w["sources"], "listings": w["listings"],
                        "empty_shelves": len(w["oos"]), "price": w["price"], "promo": w["promo"],
                        "removed": len(w["removed"]), "added": len(w["added"]),
                        "gaps": w["gaps"]["products"] if w["gaps"] else 0, "files_read": w["files_read"],
                        "shelf_check": w.get("shelf_check")})
        lines = [f"{b['brand']}: {subj.split('Subject: ')[-1]}"]
        sc = w.get("shelf_check")
        if sc:
            lines.append(f"  Автопроверка: в письме {sc['after']} из {sc['before']}, убрано {sc['before'] - sc['after']}.")
            lines += [f"  ⚠️ {an}" for an in sc["anomalies"]]
        lines += [f"  {i}. {x['host']}: {x['link']}" for i, x in enumerate(pick_links(w), 1)] or ["  пустых полок нет"]
        tg.append("\n".join(lines))
    with open(os.path.join(a.out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump({"day": day.isoformat() if day else None, "brands": summary}, f, ensure_ascii=False, indent=1)
    head = (f"Письма брендам за неделю до {day.isoformat()} готовы (черновики, не отправлены). "
            "Пустые полки у брендов с автопроверкой робот перепроверил сам; ниже 2–3 ссылки для выборочной проверки. Отправляете вы.") if day else "Письма брендам: нет данных."
    with open(os.path.join(a.out, "telegram.txt"), "w", encoding="utf-8") as f:
        f.write((head + "\n\n" + "\n\n".join(tg))[:4000])
    print(json.dumps({"day": day.isoformat() if day else None, "brands": len(summary),
                      "empty_shelves": sum(x["empty_shelves"] for x in summary)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
