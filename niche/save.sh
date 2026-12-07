#!/usr/bin/env bash
# Save one job's output to the private data repository (and the database to branch "db").
# Used by collect-all.yml. Env: DATA_TOKEN, DATA_REPO; NO_DB=1 skips the database.
set -e
git config --global user.name "storewatch-bot"
git config --global user.email "41898282+github-actions[bot]@users.noreply.github.com"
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
    git push -q -f "https://x-access-token:${DATA_TOKEN}@github.com/${DATA_REPO}.git" "$B" > /tmp/dbpush.log 2>&1 && exit 0
    sleep $((i * 10))
  done
  echo "database push failed:"; sed "s/${DATA_TOKEN}/***/g" /tmp/dbpush.log | tail -3; exit 1 )
fi
# 2) Reports, logs, usage.csv on main: retry; a failed rebase is aborted and merged instead.
cd data
git add -A
if ! git diff --cached --quiet; then
  git commit -q -m "Niche data $(date -u +%FT%H:%MZ)"
  # several niches save in parallel: retry with a random pause (usage.csv merges by union)
  for i in $(seq 1 12); do git push -q origin HEAD && break; sleep $((RANDOM % 15 + 3)); git pull -q --rebase || { git rebase --abort 2>/dev/null; git pull -q --no-rebase --no-edit -X ours || true; }; done
  git push -q origin HEAD || { echo "report push failed (database saved)"; exit 1; }
fi
cd ..
echo "saved"
