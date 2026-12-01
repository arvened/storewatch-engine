#!/usr/bin/env bash
# Save one job's output to the private data repository (and the database to branch "db").
# Used by collect-all.yml. Env: DATA_TOKEN, DATA_REPO; NO_DB=1 skips the database.
set -e
git config --global user.name "storewatch-bot"
git config --global user.email "41898282+github-actions[bot]@users.noreply.github.com"
cd data
git add -A
if ! git diff --cached --quiet; then
  git commit -q -m "Niche data $(date -u +%FT%H:%MZ)"
  for i in 1 2 3 4 5; do git push -q origin HEAD && break; git pull -q --rebase; done
fi
cd ..
# Database: one commit on branch "db", overwritten every run (repository does not grow).
if [ -z "${NO_DB:-}" ] && [ -f db-out/storewatch.db.gz ]; then
  cd db-out
  git init -q -b db
  git add storewatch.db.gz
  git commit -q -m "db $(date -u +%F)"
  git push -q -f "https://x-access-token:${DATA_TOKEN}@github.com/${DATA_REPO}.git" db > /dev/null 2>&1
fi
echo "saved"
