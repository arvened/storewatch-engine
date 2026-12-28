"""Data provenance: one row per store per run, saying how its prices were obtained.

Written next to the niche history (decision 26.12.2026, Eduard «Готовь PR»), first on the
pilot niches only. Each row answers a client's or a lawyer's question "where does this price
come from and was the shop OK with being read?":

* when the store was read, its address, and the result (ok / partial / error / skipped);
* how: the reading method (shopify, woocommerce, structured, browser);
* robots.txt: found / absent / unreadable, its HTTP status, a SHA-256 of its text (so the exact
  file of that day can be matched later without storing it), the Crawl-delay the shop asked for
  and the pause we kept (in full in strict mode, else capped at HttpClient.MAX_CRAWL_DELAY);
* why robots.txt kept the shop from being read that day (strict mode), if it did, and how the
  second try at the end of the run went (ok / failed / no time) for a robots.txt that did not answer;
* how many pages robots.txt refused (those pages were not read);
* the User-Agent we sent and how many HTTP requests we made.

No product, price or personal data is in this file. A store missing from `provenance` (fake
fetchers in tests, a store skipped by the time limit) still gets a row with empty robots fields.
"""

from __future__ import annotations

import csv
import gzip
import io
import os

from .http import USER_AGENT
from .report import StoreReport

COLUMNS = [
    "taken_at", "store_url", "result", "method",
    "robots", "robots_http", "robots_sha256", "crawl_delay_asked", "crawl_delay", "pages_refused_by_robots",
    "not_read_reason", "robots_retry", "requests", "user_agent",
]


def _result(r: StoreReport) -> str:
    if r.error:
        return "skipped" if r.error.startswith("пропущен") else "error"
    return "partial" if r.partial else "ok"


def rows(reports: list[StoreReport]) -> list[dict]:
    out = []
    for r in reports:
        p = r.provenance or {}
        skipped = _result(r) == "skipped"
        out.append({
            "taken_at": r.taken_at,
            "store_url": r.store_url,
            "result": _result(r),
            "method": r.platform or "",
            "robots": "" if skipped else p.get("robots", "not read"),
            "robots_http": p.get("robots_http", ""),
            "robots_sha256": p.get("robots_sha256", ""),
            "crawl_delay_asked": p.get("crawl_delay_asked", ""),
            "crawl_delay": p.get("crawl_delay", ""),
            "pages_refused_by_robots": p.get("pages_refused_by_robots", 0 if not skipped else ""),
            "not_read_reason": p.get("not_read_reason", ""),
            "robots_retry": p.get("robots_retry", ""),
            "requests": r.requests,
            "user_agent": USER_AGENT,
        })
    return out


def write(path: str, reports: list[StoreReport]) -> int:
    """Write the provenance CSV (gzip if `path` ends in .gz). Returns the number of rows.

    Written to a temp file first, so a stop in the middle never leaves a broken file."""
    data = rows(reports)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS)
    w.writeheader()
    w.writerows(data)
    raw = buf.getvalue().encode("utf-8")
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(gzip.compress(raw, 9, mtime=0) if path.endswith(".gz") else raw)
    os.replace(tmp, path)
    return len(data)
