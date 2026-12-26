"""Second look at "empty shelves" before a brand letter goes out (decision 26.12.2026, Eduard: «Да, всё три»).

The weekly letter (tools/brand_letter.py) lists listings that were out of stock 2+ nights. Before the draft
is saved, this module opens each listing page once more, politely (robots.txt, pause between pages, honest
User-Agent, the same HTTP client as the collector), and sorts it:

  confirmed  the page shows the product and it is still out of stock    -> stays in the letter
  in_stock   the page shows it back in stock                              -> dropped (no longer true)
  suspect    blocked (403/429/5xx), a check page ("captcha", "Just a moment"), no product on the page,
             several sizes on the page and ours cannot be told apart     -> dropped, with a flag
  skipped    robots.txt does not allow the page, or over the per-brand limit -> left as it was, counted
  error      the page could not be reached at all (network)               -> left as it was; if most pages
             fail this way the check is called off and the letter keeps its list (Eduard checks by hand)

A whole shop that flips at once (5+ of the brand's listings and at least half of them empty on the same
night) is treated as a broken shop page, not as empty shelves: its listings are dropped with a flag.
Anomalies for Eduard (Telegram, Russian): such a shop; half or more of the brand's listings empty; many
pages that could not be confirmed (the section may be unreliable this week, his rule 26.12.2026 05:52).
Shop names never go to the public log; they stay in the closed draft and in Telegram.
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CHECK_MARKERS = ("captcha", "cf-chl", "just a moment", "access denied", "datadome", "px-captcha",
                 "are you a robot", "verify you are human", "attention required")
LIMIT = 40              # pages per brand and week, at most
SHOP_FLIP_MIN = 5       # a shop needs this many brand listings before "whole shop flipped" can apply
SHOP_FLIP_SHARE = 0.5
UNRELIABLE_SHARE = 0.3  # more than this share of checked pages not confirmed -> warn Eduard


def classify_page(status, body, gtin="", product=""):
    """One listing page -> confirmed | in_stock | suspect."""
    low = (body or "")[:200000].lower()
    if status in (403, 429) or status >= 500 or any(m in low for m in CHECK_MARKERS):
        return "suspect"
    if status != 200:
        return "suspect"
    from storewatch.extract import products_from_html
    try:
        vs = products_from_html(body, "")
    except Exception:
        vs = []
    return classify_variants([(getattr(v, "gtin", "") or "", bool(v.available)) for v in vs], gtin)


def classify_variants(variants, gtin=""):
    """variants: [(gtin, available)]. Our listing is matched by barcode when the page has several sizes."""
    if not variants:
        return "suspect"
    if gtin:
        mine = [a for g, a in variants if g and g.lstrip("0") == gtin.lstrip("0")]
        if mine:
            return "in_stock" if any(mine) else "confirmed"
    avail = {a for _, a in variants}
    if avail == {False}:
        return "confirmed"
    if avail == {True}:
        return "in_stock"
    return "suspect"            # mixed sizes, ours not identifiable


def shopify_js(client, link):
    """Shopify product JSON (<link>.js) when the HTML has no product markup."""
    try:
        r = client.get(link.split("?")[0].rstrip("/") + ".js")
        if r.status != 200:
            return None
        d = json.loads(r.body)
        return [(str(v.get("barcode") or ""), bool(v.get("available"))) for v in d.get("variants") or []]
    except Exception:
        return None


def store_of(link):
    p = link.split("/")
    return "/".join(p[:3]) if len(p) >= 3 else link


def recheck(items, client=None, limit=LIMIT):
    """Return {index: status} for items (dicts with link, gtin, product)."""
    if client is None:
        from storewatch.http import HttpClient
        client = HttpClient(delay=2.0, timeout=20.0, retries=1)
    out = {}
    for i, x in enumerate(items):
        if i >= limit or not x.get("link", "").startswith("http"):
            out[i] = "skipped"
            continue
        link = x["link"]
        try:
            if not client.allowed(store_of(link), link):
                out[i] = "skipped"
                continue
            r = client.get(link, accept="text/html")
            s = classify_page(r.status, r.body, x.get("gtin", ""), x.get("product", ""))
            if s == "suspect" and r.status == 200 and "/products/" in link:
                vs = shopify_js(client, link)
                if vs:
                    s = classify_variants(vs, x.get("gtin", ""))
            out[i] = s
        except Exception:
            out[i] = "error"
    return out


def flipped_shops(oos, listings_by_host):
    """Hosts where half or more of the brand's listings went empty: a broken page, not empty shelves."""
    n = Counter(x["host"] for x in oos)
    return {h for h, k in n.items()
            if listings_by_host.get(h, 0) >= SHOP_FLIP_MIN and k / max(listings_by_host[h], 1) >= SHOP_FLIP_SHARE}


def apply(w, listings_by_host, client=None, limit=LIMIT, check=None):
    """Filter w["oos"] in place. Returns a report dict for the draft, summary and Telegram."""
    oos = w["oos"]
    bad_hosts = flipped_shops(oos, listings_by_host)
    kept_pre = [x for x in oos if x["host"] not in bad_hosts]
    flip_dropped = len(oos) - len(kept_pre)
    status = (check or recheck)(kept_pre, client, limit) if kept_pre else {}
    c = Counter(status.values())
    tried = sum(c.values()) - c["skipped"]
    if tried and c["error"] / tried > 0.5:
        rep = {"before": len(oos), "after": len(oos), "checked": 0, "confirmed": 0, "in_stock": 0, "suspect": 0,
               "skipped": c["skipped"], "error": c["error"], "flipped_shops": [], "flip_dropped": 0,
               "anomalies": [f"автопроверка не смогла открыть {c['error']} из {tried} страниц, список оставлен как был — "
                             "проверьте 2–3 ссылки вручную"]}
        w["shelf_check"] = rep
        return rep
    kept = [x for i, x in enumerate(kept_pre) if status.get(i) in ("confirmed", "skipped", "error")]
    checked = c["confirmed"] + c["in_stock"] + c["suspect"]
    rep = {"before": len(oos), "after": len(kept), "checked": checked, "confirmed": c["confirmed"],
           "in_stock": c["in_stock"], "suspect": c["suspect"], "skipped": c["skipped"], "error": c["error"],
           "flipped_shops": sorted(bad_hosts), "flip_dropped": flip_dropped, "anomalies": []}
    if bad_hosts:
        rep["anomalies"].append(f"у магазина {', '.join(sorted(bad_hosts))} за ночь опустело больше половины "
                                f"карточек бренда — похоже на сломанную страницу, убрал из письма ({flip_dropped})")
    if w.get("listings") and len(oos) / w["listings"] >= 0.5:
        rep["anomalies"].append(f"пустые полки — {len(oos)} из {w['listings']} карточек бренда, это необычно много")
    if checked >= 5 and (c["in_stock"] + c["suspect"]) / checked > UNRELIABLE_SHARE:
        rep["anomalies"].append(f"не подтвердились {c['in_stock'] + c['suspect']} из {checked} проверенных карточек — "
                                "раздел «пустые полки» на этой неделе ненадёжен, по вашему правилу его лучше выключить")
    w["oos"] = kept
    w["shelf_check"] = rep
    return rep


def listings_by_host(w_hosts):
    d = defaultdict(int)
    for h in w_hosts:
        d[h] += 1
    return dict(d)
