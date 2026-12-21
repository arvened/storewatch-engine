#!/usr/bin/env bash
# Watchdog: lists enabled niches that have no fresh daily snapshot.
# Usage: watchdog.sh <data-repo-dir> [YYYY-MM-DD = today UTC]
# Prints one line per missing niche, nothing if all is fine. Exit 0 always (the caller decides).
# Rule: a niche with "every" N (default 1) is missing if its newest non-backfill file is older
# than today minus N days. Reads only the private data repo; prints no store names or prices.
set -u
DATA="$1"
TODAY="${2:-$(date -u +%F)}"
jq -r '.niches[] | select(.on==true) | "\(.id) \(.every // 1)"' "$DATA/niches.json" |
while read -r id every; do
  latest=$(ls "$DATA/history/$id" 2>/dev/null | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}\.csv\.gz$' | sed 's/\.csv\.gz$//' | sort | tail -1)
  if [ -z "$latest" ]; then
    echo "$id: no snapshot files"
    continue
  fi
  limit=$(date -u -d "$TODAY - $every days" +%F)
  if [[ "$latest" < "$limit" ]]; then
    echo "$id: newest $latest, expected $limit or later"
  fi
done
