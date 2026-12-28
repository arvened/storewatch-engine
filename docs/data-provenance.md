# Where EU Price Index data comes from

This page describes how the collector (`EUPriceIndexBot`) obtains prices and what is recorded
about each reading. The public description of the bot is at <https://eupriceindex.com/bot/>;
this page adds the technical details and must not contradict it.

## What we read
- Only public product information that any visitor of an online shop can see without an account:
  the shop's product catalogue (Shopify `products.json`, the WooCommerce Store API, or standard
  schema.org / Open Graph markup on product pages) and its sitemaps.
- The bot has no accounts and never signs in; the page reader skips login, account and cart pages.
- What is stored per product: title, variant, SKU, brand (vendor), product type, price, the
  "was" price, availability, tags, weight, barcode (EAN/GTIN) and the time of the reading.
- No personal data is collected: no customers, reviews, names, addresses or accounts.

## How we read
- The bot identifies itself honestly:
  `EUPriceIndexBot/1.0 (+https://eupriceindex.com/bot/; partners@eupriceindex.com)`.
- robots.txt is read before a shop's pages, and every page is checked against it before it is
  requested. A page that robots.txt does not allow is not read.
- A missing robots.txt (HTTP 4xx) means the shop has set no rules, as the robots.txt standard
  (RFC 9309) says.
- If robots.txt answers with a server error (HTTP 5xx or 429) or cannot be reached, the shop is
  not read, as RFC 9309 says. At the end of the same run robots.txt is asked once more (at least
  two minutes later); only if it then answers normally is the shop read. Otherwise it is tried
  again on the next daily run.
- Pauses: at least the pause the collector is configured with between two requests to one shop,
  and the full `Crawl-delay` or `Request-rate` the shop asks for. A shop that asks for more than
  60 seconds between pages is not read that day.
- Status: these last two rules ran on the pilot niches from 27.12.2026 and apply to every
  niche from 29.12.2026.
- Captchas and blocks are never bypassed. A shop that blocks the bot is left out for that day.
- Transient errors are retried a few times with growing pauses, honouring `Retry-After`.

## What is recorded for every reading (provenance)
Every daily run writes one row per shop to a provenance file in the private data repository,
`provenance/<niche>/<day>.csv.gz` (pilot niches from 27.12.2026, every niche run by the
daily niche process from 29.12.2026). Each price in
the history has the shop and the exact time of its reading, so it can be matched to that row.

| Column | Meaning |
|---|---|
| `taken_at` | time of the reading (UTC) |
| `store_url` | the shop |
| `result` | `ok`, `partial` (only part of the catalogue read), `error`, `skipped` |
| `method` | how prices were read: `shopify`, `woocommerce`, `structured` (page markup), `browser` (page markup after the page's scripts ran) |
| `robots` | robots.txt that day: `found`, `absent` (4xx), `http <code>` (5xx or 429), `unreadable` (network error) |
| `robots_http` | HTTP status of robots.txt |
| `robots_sha256` | SHA-256 of the robots.txt text, so the exact file of that day can be proven later |
| `crawl_delay_asked` / `crawl_delay` | pause the shop asked for / pause the bot kept, seconds |
| `pages_refused_by_robots` | pages that robots.txt did not allow; they were not read |
| `not_read_reason` | why robots.txt kept the whole shop from being read that day, if it did |
| `robots_retry` | second robots.txt try at the end of the run: `ok`, `failed`, `no time` (empty when not needed) |
| `requests` | HTTP requests made to the shop |
| `user_agent` | the bot name that was sent |

The file holds no products, prices or personal data. It is kept as long as the price history.
