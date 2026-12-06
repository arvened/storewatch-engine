"""Universal reader for shops that build their product pages with scripts.

Some shops send an almost empty page and fill in products and prices in the
visitor's browser. The plain reader sees no product markup there. This adapter
runs the same universal reader (structured.py: sitemap, link crawl, markup for
Google), but opens HTML pages in a real headless Chromium (Playwright) and
reads the page after its scripts have run.

* Used only as the last attempt, after shopify / woocommerce / structured,
  and only when STOREWATCH_BROWSER=1 and Playwright is installed.
* Same rules as everywhere: robots.txt is honoured (checked before every page),
  same bot name, same pauses; captchas and blocks are never bypassed.
* Sitemaps and robots.txt are still read with the plain HTTP client.
* About 5-10 times slower, so at most STOREWATCH_BROWSER_PAGES pages per store
  (default 80); a cut catalogue is marked truncated as usual.
* Images, fonts and video are not downloaded.
"""

from __future__ import annotations

import atexit
import os
import threading

from ..http import FetchError, HttpClient, HttpResponse, NotThisPlatform
from ..models import Variant
from . import structured

NAME = "browser"
SKIP_TYPES = {"image", "font", "media"}
_local = threading.local()


def enabled() -> bool:
    if os.environ.get("STOREWATCH_BROWSER", "") not in ("1", "true", "yes"):
        return False
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


def _page(user_agent: str):
    """One Chromium per thread (Playwright objects must stay in their thread)."""
    page = getattr(_local, "page", None)
    if page is not None:
        return page
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True)
    ctx = browser.new_context(user_agent=user_agent, java_script_enabled=True)
    ctx.route("**/*", lambda r: r.abort() if r.request.resource_type in SKIP_TYPES else r.continue_())
    page = ctx.new_page()
    _local.page, _local.pw, _local.browser = page, pw, browser

    def close():
        try:
            browser.close()
            pw.stop()
        except Exception:
            pass
    atexit.register(close)
    return page


def render_get(plain_get):
    """HttpGet that renders HTML pages in the browser and leaves everything else to plain_get."""
    def get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
        if "text/html" not in headers.get("Accept", ""):
            return plain_get(url, headers, timeout)
        page = _page(headers.get("User-Agent", ""))
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass                                   # pages with endless polling: take what is there
            status = resp.status if resp else 200
            hdrs = dict(resp.headers) if resp else {}
            hdrs["X-Final-URL"] = page.url
            return HttpResponse(status, page.content(), hdrs)
        except Exception as e:                         # browser error -> treated as a network error
            raise OSError(f"browser: {e}") from e
    return get


def fetch(client: HttpClient, store: str, max_pages: int = 300) -> list[Variant]:
    if not enabled():
        raise NotThisPlatform("browser reader is off (STOREWATCH_BROWSER=1 and Playwright needed)")
    limit = min(max_pages, int(os.environ.get("STOREWATCH_BROWSER_PAGES", "80")))
    plain = client.http_get
    client.http_get = render_get(plain)
    try:
        variants = structured.fetch(client, store, limit)
    except NotThisPlatform as e:
        raise NotThisPlatform(f"even after scripts ran: {e}") from e
    except FetchError:
        raise
    finally:
        client.http_get = plain
    return variants
