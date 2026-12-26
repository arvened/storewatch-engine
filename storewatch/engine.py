"""One monitoring cycle: fetch every store, save, diff, report.

Stores are fetched in parallel threads (one polite HTTP client per store, so
the per-site delay is unchanged); everything touching the database happens
in the calling thread, in the stores' original order.
"""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor

from .diff import DiffConfig, catalog_summary, diff_snapshots
from .fetcher import CatalogFetcher, FetchError
from .report import StoreReport
from .storage import Storage, now_iso


def _provenance(fetcher) -> dict | None:
    """robots.txt facts for the store just read (data provenance, 26.12.2026). Never raises."""
    try:
        f = getattr(fetcher, "provenance", None)
        return f() if callable(f) else None
    except Exception:
        return None


def _fetch_one(fetcher, url: str, known: str | None, memory: dict | None,
               only: list[str] | None = None) -> dict:
    req0 = getattr(fetcher, "requests", 0)
    kw = {}
    if memory is not None:
        kw["memory"] = memory
    if only:
        kw["only"] = only
    try:
        platform, variants = fetcher.fetch(url, known, **kw)
    except (FetchError, ValueError) as e:
        return {"error": str(e), "requests": getattr(fetcher, "requests", 0) - req0,
                "provenance": _provenance(fetcher)}
    except Exception as e:                      # one broken shop must never stop the whole niche
        return {"error": f"unexpected error: {e!r}"[:300], "requests": getattr(fetcher, "requests", 0) - req0,
                "provenance": _provenance(fetcher)}
    return {
        "provenance": _provenance(fetcher),
        "platform": platform, "variants": variants,
        "learned": getattr(fetcher, "learned", None),
        "partial": bool(getattr(fetcher, "truncated", False)),
        "requests": getattr(fetcher, "requests", 0) - req0,
    }


def run_cycle(storage: Storage, fetcher: CatalogFetcher,
              cfg: DiffConfig | None = None, market: str | None = None,
              skip_platforms: tuple[str, ...] = (), workers: int = 1) -> list[StoreReport]:
    stores = storage.stores(market)
    jobs = []                                   # (store row, memory) in original order
    for st in stores:
        known = st["platform"]
        memory = None if known in skip_platforms else (
            storage.page_memory(st["url"]) if known in (None, "structured", "browser") else None)
        jobs.append((st, memory))

    parallel = workers > 1 and hasattr(fetcher, "clone") and len(jobs) > 1

    # Optional time limit for the whole cycle (unix time). Stores not started by then are
    # skipped, so the run still saves what it has instead of being killed from outside.
    deadline = float(os.environ.get("STOREWATCH_DEADLINE") or 0)

    def work(job):
        st, memory = job
        if st["platform"] in skip_platforms:
            return {"skipped": True}
        if deadline and time.time() > deadline:
            return {"skipped": True, "reason": "пропущен: лимит времени запуска"}
        f = fetcher.clone() if parallel else fetcher
        # one shop may take at most STOREWATCH_STORE_MAX_MIN minutes (default 45) and never runs
        # past the run deadline + 15 min, so a single slow shop cannot get the whole run killed
        cap = time.time() + 60 * float(os.environ.get("STOREWATCH_STORE_MAX_MIN") or 45)
        if deadline:
            cap = min(cap, deadline + 15 * 60)
        if hasattr(f, "client"):
            f.client.stop_at = cap
        only = [w for w in (st["url_filter"] or "").split(",") if w] if "url_filter" in st.keys() else []
        return _fetch_one(f, st["url"], st["platform"], memory, only or None)

    if parallel:
        with ThreadPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
            results = list(pool.map(work, jobs))
    else:
        results = [work(j) for j in jobs]

    reports: list[StoreReport] = []
    for (st, _), res in zip(jobs, results):
        url, name, known = st["url"], st["name"], st["platform"]
        if res.get("skipped"):
            reports.append(StoreReport(url, name, now_iso(), {}, None, platform=known,
                                       error=res.get("reason", "пропущен в режиме экономии минут")))
            continue
        if "error" in res:
            storage.save_error(url, res["error"])
            reports.append(StoreReport(url, name, now_iso(), {}, None, error=res["error"],
                                       platform=known or "", requests=res["requests"],
                                       provenance=res.get("provenance")))
            continue
        platform = res["platform"]
        if platform != known:
            storage.set_platform(url, platform)
        if res["learned"]:
            storage.save_page_memory(url, res["learned"])
        storage.save_snapshot(url, res["variants"], partial=res["partial"])
        snaps = storage.last_ok_snapshots(url, 2)
        after = storage.variants(snaps[0]["id"])
        diff = None
        if len(snaps) == 2:
            before = storage.variants(snaps[1]["id"])
            full = not (snaps[0]["partial"] or snaps[1]["partial"])
            diff = diff_snapshots(url, before, after, cfg, assortment=full)
        reports.append(StoreReport(url, name, snaps[0]["taken_at"], catalog_summary(after), diff,
                                   platform=platform, partial=res["partial"], requests=res["requests"],
                                   provenance=res.get("provenance")))
    return reports
