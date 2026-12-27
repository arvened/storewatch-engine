#!/usr/bin/env bash
# Save one job's output to the private data repository (and the database to branch "db").
# Used by collect-all.yml and collect-americas.yml. Env: DATA_TOKEN, DATA_REPO; NO_DB=1 skips the database.
# Precivista (decision 24.12.2026, Americas in their own folder us/ and own R2 prefix):
#   STATUS_DIR = where saved.csv goes (default data/status), R2_PREFIX = prefix of the R2 key (default none).
#   Both defaults keep the EU night exactly as before.
set -e
ST="${STATUS_DIR:-data/status}"
git config --global user.name "storewatch-bot"
git config --global user.email "41898282+github-actions[bot]@users.noreply.github.com"
# 0) Copy to Cloudflare R2 (decision 15.12.2026): only the niche's own stores, and only while R2 stays <= 8 GB
#    (free plan is 10 GB; Eduard: "Контролируй, пока платить не можем"). Never fails the save.
if [ -z "${NO_DB:-}" ] && [ -f db-out/storewatch.db.gz ] && [ -n "${R2_ACCESS_KEY_ID:-}" ]; then
  ( set +e
    N="${DB_BRANCH:-db-${NICHE}}"; N="${N#db-}"; T=$(mktemp -d)
    gunzip -c db-out/storewatch.db.gz > "$T/s.db" && { python3 tools/r2_slim.py "$T/s.db" "$N" >/dev/null
      # 23.12.2026 (Eduard: «Да, делай»): the R2 copy keeps only the last day; history is in R2 as changes.
      # Pilot on cosmetics-de + cards 24.12 was clean, so all niches from 24.12; the git database keeps its 30 days.
      python3 tools/r2_keep.py "$T/s.db" 2 || echo "r2 copy: trim skipped, full copy saved"
      gzip -6 -c "$T/s.db" > "$T/s.gz"; }
    KEY="${R2_PREFIX:-}db/$N/storewatch.db.gz"; NEW=$(stat -c %s "$T/s.gz" 2>/dev/null || echo 0)
    TOT=$(bash niche/r2.sh total 2>/dev/null); OLD=$(bash niche/r2.sh size "$KEY" 2>/dev/null)
    if [ "$NEW" -gt 0 ] && [ -n "$TOT" ]; then
      AFTER=$(( TOT - ${OLD:-0} + NEW ))
      if [ "$AFTER" -le 8000000000 ]; then
        bash niche/r2.sh put "$T/s.gz" "$KEY" && echo "R2: $N saved, total $(( AFTER / 1000000 )) MB of 10000" \
          && [ -s db-out/saved_day ] && mkdir -p "$ST" && echo "$(date -u +%F),$N,r2,$(cat db-out/saved_day)" >> "$ST/saved.csv"
      else
        echo "R2 LIMIT: $N not saved, total would be $(( AFTER / 1000000 )) MB > 8000"
      fi
    else
      echo "R2: $N skipped (no copy or R2 not reachable)"
    fi
    rm -rf "$T" ) || true
fi
# 1) Database first: its own branch, never conflicts, so a failed report push cannot lose prices.
# Database: one commit on branch "db-<niche>" (own branch per niche, so niches run in parallel),
# overwritten every run (repository does not grow). DB_BRANCH overrides the name.
if [ -z "${NO_DB:-}" ] && [ -f db-out/storewatch.db.gz ]; then
  ( cd db-out
  B="${DB_BRANCH:-db-${NICHE:?}}"
  git init -q -b "$B"
  # GitHub refuses files over 100 MB: store big databases in 90 MB parts (joined again on restore)
  if [ "$(stat -c %s storewatch.db.gz)" -gt 94371840 ]; then
    split -b 90m -d -a 2 storewatch.db.gz storewatch.db.gz.part-
    rm storewatch.db.gz
  fi
  git add storewatch.db.gz* 
  git commit -q -m "db $(date -u +%F)"
  for i in 1 2 3 4; do
    if git push -q -f "https://x-access-token:${DATA_TOKEN}@github.com/${DATA_REPO}.git" "$B" > /tmp/dbpush.log 2>&1; then
      # archive control (main law 20.12.2026): which data day this saved database holds
      # only a run that collected writes a row (a backup run that skipped the niche has no saved_day)
      if [ -s saved_day ]; then mkdir -p "../$ST" && echo "$(date -u +%F),${B#db-},db,$(cat saved_day)" >> "../$ST/saved.csv"; fi
      exit 0
    fi
    sleep $((i * 10))
  done
  echo "database push failed:"; sed "s/${DATA_TOKEN}/***/g" /tmp/dbpush.log | tail -3; exit 1 )
fi
# 2) Reports, logs, usage.csv on main: retry; a failed rebase is aborted and merged instead.
cd data
# GitHub refuses files over 100 MB and then the whole push fails (20.12.2026: reports/sneakers/latest.json
# 114 MB lost the day's history and usage). Compress big plain files; drop what is still too big.
find . -path ./.git -prune -o -type f -size +90M ! -name '*.gz' -print | while IFS= read -r f; do
  gzip -9 -f "$f" && echo "big file compressed: ${f}.gz ($(( $(stat -c %s "${f}.gz") / 1000000 )) MB)"
done
find . -path ./.git -prune -o -type f -size +95M -print | while IFS= read -r f; do
  echo "too big for GitHub even compressed, not saved: $f"; rm -f "$f"
done
git add -A
if ! git diff --cached --quiet; then
  git commit -q -m "Niche data $(date -u +%FT%H:%MZ)"
  # several niches save in parallel: retry with a random pause (usage.csv merges by union)
  # 27.12.2026: a fetch that broke off (network) left no rebase to abort; under set -e that abort ended
  # the save before history and usage were pushed (cosmetics-fr). Every step of the retry may fail now.
  for i in $(seq 1 12); do git push -q origin HEAD && break; sleep $((RANDOM % 15 + 3)); git pull -q --rebase || { git rebase --abort 2>/dev/null || true; git pull -q --no-rebase --no-edit -X ours || true; }; done
  git push -q origin HEAD || { echo "report push failed (database saved)"; exit 1; }
fi
cd ..
echo "saved"
