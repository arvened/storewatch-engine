# storewatch-engine

Price-monitoring engine: reads public product catalogues (Shopify, WooCommerce, and any shop
with standard product markup), compares with the previous snapshot, reports price changes,
discounts, stock, new and removed products. Respects robots.txt.

This repository holds **code only** — no store lists, no prices, no reports.

## How a niche runs
- `.github/workflows/collect-all.yml` — ONE daily process for all niches. The list of niches is the
  registry `niches.json` in the private data repo; a new niche or country = one line there plus a
  store file, no code change. Ends with one summary for all niches (`status/latest.md`, private).
  Manual run: `only` = some codes, `mode=check` = only test every store.
- Store list comes from a secret (`STORES_A`), never from a file in this repo.
- All output (reports, price history, logs, database) is written to a **private** data
  repository (`<owner>/storewatch-data`, via the `DATA_TOKEN` secret). The public log shows only
  `stores=N exit=X`; every store host is also masked.

## Data provenance
Where the data comes from, what the bot respects and what is recorded per shop and day:
[`docs/data-provenance.md`](docs/data-provenance.md). Pilot niches write
`provenance/<niche>/<day>.csv.gz` to the private data repo (outside `history/`).

## Tests
```
python -m unittest discover -s tests
```
