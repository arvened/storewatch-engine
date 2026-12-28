#!/usr/bin/env bash
# One daily run of one niche. Called by .github/workflows/niche.yml.
#
# The public log of this repository must never show a store address, a product or a price.
# So: store addresses come only from the NICHE_STORES secret, every host is masked in the log,
# and ALL program output goes to a log file inside the PRIVATE data repository (DATA_DIR).
# The public log shows only counts and the exit code.
#
# Inputs (environment):
#   NICHE_STORES  store list, same format as markets/*.txt   (secret)
#   NICHE         market code, e.g. pl-equip                  (secret or plain)
#   DATA_DIR      checkout of the private data repository
#   DB_DIR        checkout of the private repository's "db" branch (database between runs)
set -uo pipefail

: "${NICHE_STORES:?NICHE_STORES secret is empty}"
: "${NICHE:?NICHE is empty}"
: "${DATA_DIR:?}" "${DB_DIR:?}"
# Tolerate how a secret was typed on a phone: spaces, line breaks, capitals.
NICHE=$(printf '%s' "$NICHE" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')
# A token pasted into the wrong secret must never end up in file names or logs.
case "$NICHE $NICHE_STORES" in *github_pat_*|*ghp_*|*gho_*|*ghs_*) echo "A token is pasted into NICHE or STORES secret - stop."; exit 2;; esac
case "$NICHE" in *[!a-z0-9_-]*|"") echo "NICHE must be a-z 0-9 _ -"; exit 2;; esac

DAY=$(date -u +%F)
START=$(date +%s)
# Backup scheduled runs: nothing to do if this niche was already collected today.
if { [ "${GITHUB_EVENT_NAME:-}" = "schedule" ] || [ "${AUTO_RUN:-}" = "1" ]; } && grep -q "^$DAY,$NICHE," "$DATA_DIR/usage.csv" 2>/dev/null; then
  echo "already collected today - backup run skipped"
  exit 0
fi
# Automatic retry (RETRY=1): a niche whose day is already in the archive is not collected again,
# so a retry never overwrites a saved day (21.12.2026: a retry re-collected 48 saved niches).
if [ "${RETRY:-}" = "1" ] && [ -s "$DATA_DIR/history/$NICHE/$DAY.csv.gz" ]; then
  echo "already saved today - retry skipped"
  exit 0
fi
WORK=$(mktemp -d)
STORES="$WORK/stores.txt"
printf '%s\n' "$NICHE_STORES" > "$STORES"

# Hide every store host from the public log, just in case something slips through.
while IFS= read -r line; do
  line=${line%%#*}; host=${line%%|*}; host=$(echo "$host" | tr -d '[:space:]')
  host=${host#*://}; host=${host%%/*}; host=${host%%:*}
  [ -n "$host" ] && [ -n "${GITHUB_ACTIONS:-}" ] && echo "::add-mask::$host"
done < "$STORES"

mkdir -p "$DATA_DIR/logs" "$DATA_DIR/reports/$NICHE" "$DATA_DIR/history/$NICHE" "$DB_DIR"
LOG="$DATA_DIR/logs/$DAY-$NICHE.log"
export STOREWATCH_DB="$WORK/storewatch.db"
[ -f "$DB_DIR/storewatch.db.gz" ] && gunzip -c "$DB_DIR/storewatch.db.gz" > "$STOREWATCH_DB"

STATUS=0
(
  echo "== $(date -u +%FT%TZ) niche=$NICHE"
  python -m storewatch sync "$STORES" --market "$NICHE"
  # RUN_LIMIT_MIN: stores not started within this time are skipped (everything read is saved)
  if [ -n "${RUN_LIMIT_MIN:-}" ]; then export STOREWATCH_DEADLINE=$(( $(date +%s) + RUN_LIMIT_MIN * 60 )); fi
  # Data provenance (Eduard «Готовь PR», 26.12.2026): one row per store - robots.txt state, its hash,
  # reading method, refused pages. Pilot niches first (PILOT=1), kept OUTSIDE history/ so the archive
  # control, the R2 copy of history and the quarantine never see it.
  # strict robots.txt is on by default in the engine since 28.12.2026 (robots.txt 5xx/429 or unreachable =
  # shop not read today, RFC 9309; Crawl-delay kept in full, over 60 s = not read today); after two clean
  # pilot nights (27-28.12) the provenance record goes to every niche too (Eduard «После ночи 28.12»).
  mkdir -p "$DATA_DIR/provenance/$NICHE"
  PROV=(--provenance "$DATA_DIR/provenance/$NICHE/$DAY.csv.gz")
  python -m storewatch run --market "$NICHE" --keep 30 \
    --md "$DATA_DIR/reports/$NICHE/$DAY.md" --json "$DATA_DIR/reports/$NICHE/latest.json" \
    --usage "$DATA_DIR/usage.csv" "${PROV[@]}"
  code=$?
  echo "run exit code: $code"
  # Prices first (fix 20.12.2026): the day's history and database are saved BEFORE barcode reading,
  # so a slow gtin-fill can never lose the day's prices (17-20.12 it ran into the hard stop).
  if [ -z "$(ls -A "$DATA_DIR/history/$NICHE")" ]; then
    python -m storewatch export --market "$NICHE" --all --gtin --csv "$DATA_DIR/history/$NICHE/backfill-$DAY.csv.gz"
  else
    python -m storewatch export --market "$NICHE" --gtin --csv "$DATA_DIR/history/$NICHE/$DAY.csv.gz"
  fi
  # Gate checklist (Eduard «Все пять», 23.12.2026; all niches since «Делай, как считаешь нужным», 25.12.2026,
  # after two clean pilot nights): stale, zero-price and collapsed-shop rows leave the day's history for
  # quarantine/<niche>/ (moved, never deleted); ±40% jumps stay in the history and are only listed there.
  # A niche with "quarantine": false in the registry is left out (QUARANTINE_OFF=1).
  if [ "${QUARANTINE_OFF:-}" != "1" ] && [ -s "$DATA_DIR/history/$NICHE/$DAY.csv.gz" ]; then
    python niche/quarantine.py "$DATA_DIR/history/$NICHE" "$DATA_DIR/quarantine/$NICHE" "$DAY" \
      || echo "quarantine failed: $? (history left as exported)"
  fi
  gzip -c "$STOREWATCH_DB" > "$DB_DIR/.db-tmp.gz" && mv "$DB_DIR/.db-tmp.gz" "$DB_DIR/storewatch.db.gz" \
    && echo "$DAY" > "$DB_DIR/saved_day"
  # Price outlier bound (Eduard «Применить оба в ветке», 23.12.2026): opt-in per niche ("outlier": X in the
  # registry, first tea): rows at >= X times their old or previous price move to quarantine (never deleted).
  if [ -n "${OUTLIER_X:-}" ] && [ -s "$DATA_DIR/history/$NICHE/$DAY.csv.gz" ]; then
    python niche/outlier.py "$DATA_DIR/history/$NICHE" "$DATA_DIR/quarantine/$NICHE" "$DAY" --x "$OUTLIER_X" \
      || echo "outlier bound failed: $? (history left as exported)"
  fi
  # Opt-in per niche (GTIN_COMPARE=1): barcodes from Shopify product pages, with a time cap that ends
  # 15 min before the workflow's hard stop (LIMIT_MIN+20). Found barcodes reach the history next day.
  if [ "${GTIN_COMPARE:-}" = "1" ]; then
    GT_LEFT=$(( START + (${LIMIT_MIN:-60} + 5) * 60 - $(date +%s) ))
    if [ "$GT_LEFT" -gt 60 ]; then timeout "$GT_LEFT" python -m storewatch gtin-fill --market "$NICHE" || echo "gtin-fill stopped: $?"
    else echo "gtin-fill skipped: no time left"; fi
  fi
  if [ "${GTIN_COMPARE:-}" = "1" ]; then
    python -m storewatch compare --market "$NICHE" --ebay \
      --md "$DATA_DIR/reports/$NICHE/$DAY-compare.md" --csv "$DATA_DIR/reports/$NICHE/compare-latest.csv"
    [ -f "$DATA_DIR/reports/$NICHE/$DAY-compare.md" ] && cp "$DATA_DIR/reports/$NICHE/$DAY-compare.md" "$DATA_DIR/reports/$NICHE/compare-latest.md"
  fi
  [ -f "$DATA_DIR/reports/$NICHE/$DAY.md" ] && cp "$DATA_DIR/reports/$NICHE/$DAY.md" "$DATA_DIR/reports/$NICHE/latest.md"
  exit "$code"
) >> "$LOG" 2>&1
code=$?
# 0 = all stores read; 4 = some stores unreadable (listed in the private report). Both are normal.
if [ "$code" -ne 0 ] && [ "$code" -ne 4 ]; then STATUS=$code; fi

# write to a temp file first: a hard stop in the middle must not leave a broken database
gzip -c "$STOREWATCH_DB" > "$DB_DIR/.db-tmp.gz" 2>/dev/null && mv "$DB_DIR/.db-tmp.gz" "$DB_DIR/storewatch.db.gz" || rm -f "$DB_DIR/.db-tmp.gz"
N=$(grep -cvE '^\s*(#|$)' "$STORES" || true)
rm -rf "$WORK"

# The only lines that reach the public log:
echo "niche run finished: stores=$N exit=$code (details in the private repository, logs/)"
exit $STATUS
