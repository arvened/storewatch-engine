#!/usr/bin/env bash
# Cloudflare R2 helper (decision 15.12.2026: data moves from git to R2, bucket "eupricedata" in Eduard's account).
# Needs R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY. Endpoint: EU-jurisdiction bucket first, then the default one.
#   r2.sh put LOCAL KEY | get KEY LOCAL | ls [PREFIX] | du
set -e
export AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID" AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY" AWS_DEFAULT_REGION=auto
# newer AWS CLI sends extra checksums that R2 may reject
export AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required
ACC="${R2_ACCOUNT_ID:-e595c7373bd1df88ee0e305ecd84a492}"
B="${R2_BUCKET:-eupricedata}"
if [ -z "${R2_ENDPOINT:-}" ]; then
  for e in "https://$ACC.eu.r2.cloudflarestorage.com" "https://$ACC.r2.cloudflarestorage.com"; do
    # a bucket-scoped key may not allow bucket-level calls: test with a one-object listing
    if aws s3api list-objects-v2 --bucket "$B" --max-keys 1 --endpoint-url "$e" >/dev/null 2>/tmp/r2err; then R2_ENDPOINT="$e"; break; fi
    echo "R2 $e: $(tail -1 /tmp/r2err)" >&2
  done
fi
[ -n "${R2_ENDPOINT:-}" ] || { echo "R2: bucket $B not reachable (check keys)"; exit 1; }
A=(--endpoint-url "$R2_ENDPOINT")
case "$1" in
  put) aws s3 cp "$2" "s3://$B/$3" "${A[@]}" --only-show-errors ;;
  get) aws s3 cp "s3://$B/$2" "$3" "${A[@]}" --only-show-errors ;;
  ls)  aws s3 ls "s3://$B/${2:-}" --recursive "${A[@]}" ;;
  du)  aws s3 ls "s3://$B/" --recursive --summarize "${A[@]}" | tail -2 ;;
  endpoint) echo "$R2_ENDPOINT" ;;
  total) aws s3 ls "s3://$B/" --recursive --summarize "${A[@]}" | awk '/Total Size/{print $3}' ;;
  size)  aws s3 ls "s3://$B/$2" "${A[@]}" | awk '{s+=$3} END{print s+0}' ;;
esac
