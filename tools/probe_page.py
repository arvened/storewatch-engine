"""One-off probe: honour robots.txt, then render a page in Chromium and print visible table rows."""
import sys, urllib.robotparser, urllib.request
from urllib.parse import urlparse
UA = "EUPriceIndexBot/1.0 (+https://eupriceindex.com/bot/; partners@eupriceindex.com)"
url = sys.argv[1]
p = urlparse(url); robots = f"{p.scheme}://{p.netloc}/robots.txt"
try:
    txt = urllib.request.urlopen(urllib.request.Request(robots, headers={"User-Agent": UA}), timeout=30).read().decode("utf-8", "replace")
except Exception as e:
    print("robots.txt not readable:", e); sys.exit(0)
print("---- robots.txt ----"); print(txt[:3000]); print("--------------------")
rp = urllib.robotparser.RobotFileParser(); rp.parse(txt.splitlines())
if not rp.can_fetch(UA, url):
    print("DISALLOWED by robots.txt — stop."); sys.exit(0)
print("allowed by robots.txt")
from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
    b = pw.chromium.launch(); pg = b.new_page(user_agent=UA)
    r = pg.goto(url, timeout=60000, wait_until="networkidle"); print("HTTP", r.status if r else None)
    pg.wait_for_timeout(8000)
    rows = pg.eval_on_selector_all("table tr", "els=>els.map(e=>e.innerText.replace(/\\s+/g,' ').trim()).filter(t=>t)")
    print("table rows:", len(rows))
    for t in rows[:40]: print(" |", t[:200])
    if not rows:
        print(pg.inner_text("body")[:3000])
    b.close()
