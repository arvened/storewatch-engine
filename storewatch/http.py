"""Polite HTTP client shared by all platform adapters.

* honours robots.txt (stdlib ``urllib.robotparser``);
* identifies itself with an honest User-Agent;
* waits between requests to the same store;
* retries transient errors (429, 5xx, network) with exponential backoff.

The transport (``http_get``) is injectable so tests run without network.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import time
import urllib.error
import http.client
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from typing import Callable

USER_AGENT = "EUPriceIndexBot/1.0 (+https://eupriceindex.com/bot/; partners@eupriceindex.com)"


@dataclass
class HttpResponse:
    status: int
    body: str
    headers: dict[str, str] = field(default_factory=dict)

    def header(self, name: str) -> str | None:
        name = name.lower()
        for k, v in self.headers.items():
            if k.lower() == name:
                return v
        return None


HttpGet = Callable[[str, dict[str, str], float], HttpResponse]


def urllib_get(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
    """Default HTTP GET using only the standard library."""
    # Shops sometimes link to pages with spaces or other unsafe characters
    # ("/fr/plan du site"); percent-encode them instead of crashing the run.
    if any(c.isspace() or ord(c) > 126 for c in url):
        url = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(20 * 1024 * 1024)
            if raw[:2] == b"\x1f\x8b":                  # gzipped file, e.g. sitemap.xml.gz
                try:
                    raw = gzip.decompress(raw)
                except (OSError, EOFError):
                    pass
            charset = resp.headers.get_content_charset() or "utf-8"
            try:
                "".encode(charset)
            except LookupError:                         # e.g. "utf8mb4" announced by some shops
                charset = "utf-8"
            hdrs = dict(resp.headers)
            hdrs["X-Final-URL"] = getattr(resp, "url", None) or url   # after redirects
            return HttpResponse(resp.status, raw.decode(charset, errors="replace"), hdrs)
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        except (http.client.HTTPException, OSError):
            body = ""
        return HttpResponse(e.code, body, dict(e.headers or {}))
    except http.client.HTTPException as e:              # IncompleteRead, RemoteDisconnected, BadStatusLine ...
        raise OSError(f"broken HTTP response: {e!r}"[:200]) from e   # -> network error for this shop only


class FetchError(Exception):
    """A store could not be read."""


class NotThisPlatform(FetchError):
    """The store does not look like the platform an adapter handles."""


class HttpClient:
    def __init__(
        self,
        http_get: HttpGet = urllib_get,
        delay: float = 1.0,
        timeout: float = 20.0,
        retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.http_get = http_get
        self.delay = delay
        self.timeout = timeout
        self.retries = retries
        self.sleep = sleep
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.notes: dict[str, object] = {}       # per-fetch remarks from adapters, e.g. truncated
        self.requests = 0                        # HTTP requests made (for usage control)
        self._host_delay: dict[str, float] = {}  # Crawl-delay from robots.txt, per host
        self._last: dict[str, float] = {}
        # data provenance (26.12.2026): what robots.txt said for each store, and how many pages it refused
        self.robots_info: dict[str, dict] = {}
        self.robots_refused: dict[str, int] = {}
        # strict robots.txt (Eduard «Да, делать», 26.12.2026; pilot niches first): a robots.txt that
        # answers 5xx/429 or cannot be reached means "read nothing today" (RFC 9309 2.3.1.4), and a
        # Crawl-delay is kept in full; a shop asking more than SKIP_CRAWL_DELAY is not read today.
        # on for every niche since 28.12.2026 (Eduard «После ночи 28.12»); STOREWATCH_STRICT_ROBOTS=0 = old mode
        self.strict = os.environ.get("STOREWATCH_STRICT_ROBOTS", "1") != "0"
        self.robots_stop: dict[str, str] = {}    # store -> why it must not be read today (strict mode)
        self.robots_unavailable: set[str] = set()  # stopped because robots.txt failed (worth a 2nd try)
        self.stop_at: float = 0.0                # unix time; past it every request fails (per-store time cap)

    def _headers(self, accept: str) -> dict[str, str]:
        return {"User-Agent": USER_AGENT, "Accept": accept}

    MAX_CRAWL_DELAY = 10.0      # old mode only: a site asking for more is read at this pace
    SKIP_CRAWL_DELAY = 60.0     # strict mode: a site asking for more than this is left out for the day

    def _throttle(self, url: str) -> None:
        host = url.split("/")[2] if "://" in url else url
        last = self._last.get(host)
        delay = max(self.delay, self._host_delay.get(host, 0.0))
        if last is not None and delay > 0:
            wait = delay - (time.monotonic() - last)
            if wait > 0:
                self.sleep(wait)
        self._last[host] = time.monotonic()

    def get(self, url: str, accept: str = "application/json") -> HttpResponse:
        if self.stop_at and time.time() > self.stop_at:
            raise FetchError("time limit for this store reached (catalogue too slow or too large)")
        attempt = 0
        while True:
            self._throttle(url)
            self.requests += 1
            try:
                resp = self.http_get(url, self._headers(accept), self.timeout)
            except (http.client.InvalidURL, ValueError) as e:
                raise FetchError(f"bad url {url!r}: {e}") from e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt >= self.retries:
                    raise FetchError(f"network error for {url}: {e}") from e
            else:
                if resp.status != 429 and resp.status < 500:
                    return resp
                if attempt >= self.retries:
                    return resp
                ra = resp.header("Retry-After")
                if ra and ra.isdigit():
                    self.sleep(min(int(ra), 60))
                    attempt += 1
                    continue
            self.sleep(2 ** attempt)
            attempt += 1

    def _robots_for(self, store: str) -> urllib.robotparser.RobotFileParser | None:
        if store not in self._robots:
            rp = None
            info: dict[str, object] = {"robots": "unreadable", "robots_http": "", "robots_sha256": "",
                                       "crawl_delay_asked": "", "crawl_delay": ""}
            try:
                resp = self.get(store + "/robots.txt", accept="text/plain")
                info["robots_http"] = resp.status
                # 4xx (except 429) = no robots.txt, no rules; 5xx/429 = the shop's server failed
                info["robots"] = ("found" if resp.status == 200 else
                                  "absent" if 400 <= resp.status < 500 and resp.status != 429
                                  else f"http {resp.status}")
                if self.strict and (resp.status >= 500 or resp.status == 429):
                    self.robots_stop[store] = f"robots.txt answered HTTP {resp.status}: shop not read today (RFC 9309)"
                    self.robots_unavailable.add(store)
                if resp.status == 200:
                    info["robots_sha256"] = hashlib.sha256(resp.body.encode("utf-8", "replace")).hexdigest()
                    rp = urllib.robotparser.RobotFileParser()
                    rp.parse(resp.body.splitlines())
                    wanted = 0.0
                    try:
                        cd = rp.crawl_delay(USER_AGENT)
                        if cd:
                            wanted = float(cd)
                        rr = rp.request_rate(USER_AGENT)
                        if rr and rr.requests:
                            wanted = max(wanted, rr.seconds / rr.requests)
                    except (TypeError, ValueError, AttributeError):
                        pass
                    if wanted > 0:
                        host = store.split("/")[2]
                        self._host_delay[host] = wanted if self.strict else min(wanted, self.MAX_CRAWL_DELAY)
                        info["crawl_delay_asked"] = wanted
                        info["crawl_delay"] = self._host_delay[host]
                        if self.strict and wanted > self.SKIP_CRAWL_DELAY:
                            self.robots_stop[store] = (f"robots.txt asks {wanted:g} s between pages (over "
                                                       f"{self.SKIP_CRAWL_DELAY:g} s): shop not read today")
            except FetchError:
                rp = None
                if self.strict:
                    self.robots_stop[store] = "robots.txt could not be reached: shop not read today (RFC 9309)"
                    self.robots_unavailable.add(store)
            self._robots[store] = rp
            self.robots_info[store] = info
        return self._robots[store]

    def allowed(self, store: str, path_or_url: str) -> bool:
        """robots.txt check. Missing robots.txt (4xx) means allowed. A 5xx/429 or unreachable
        robots.txt means allowed in the old mode and nothing allowed in strict mode."""
        rp = self._robots_for(store)
        url = path_or_url if "://" in path_or_url else store + path_or_url
        if store in self.robots_stop:
            ok = False
        else:
            ok = True if rp is None else rp.can_fetch(USER_AGENT, url)
        if not ok:
            self.robots_refused[store] = self.robots_refused.get(store, 0) + 1
        return ok

    def provenance(self, store: str) -> dict:
        """What this client knows about how `store` was read: robots.txt state and refused pages."""
        info = dict(self.robots_info.get(store) or {"robots": "not read", "robots_http": "", "robots_sha256": "",
                                                    "crawl_delay_asked": "", "crawl_delay": ""})
        info["pages_refused_by_robots"] = self.robots_refused.get(store, 0)
        info["not_read_reason"] = self.robots_stop.get(store, "")
        info["robots_unavailable"] = store in self.robots_unavailable   # engine retries these once
        return info

    def stop_reason(self, store: str) -> str | None:
        """Strict mode: why robots.txt says this store must not be read today (None = may be read)."""
        self._robots_for(store)
        return self.robots_stop.get(store)

    def sitemaps(self, store: str) -> list[str]:
        rp = self._robots_for(store)
        if store in self.robots_stop:
            return []
        # some shops write "Sitemap: /sitemap.xml" (relative) - resolve against the store
        return [urllib.parse.urljoin(store.rstrip("/") + "/", u.strip())
                for u in (rp.site_maps() or [])] if rp is not None else []
