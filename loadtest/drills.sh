#!/bin/sh
# Failure drills under load: kill one backend, bring it back, restart Redis, while k6 runs.
# k6's own counters (messages_lost, messages_duplicated) then show whether anything was lost.
#
#   RATE_LOGIN_PER_MIN=100000 RATE_SESSIONS_PER_MIN=100000 docker compose up -d
#   sh loadtest/drills.sh
set -e
VISITORS=${VISITORS:-300}
HOLD_S=${HOLD_S:-150}

docker compose --profile load run --rm -e VISITORS="$VISITORS" -e HOLD_S="$HOLD_S" -e ARRIVALS_PER_S=20 k6 \
  run --quiet --summary-export /scripts/results/drills-summary.json /scripts/k6.js > loadtest/results/drills-k6.txt 2>&1 &
K6=$!

sleep 60
echo "$(date -u +%T) kill api-1";        docker compose kill api-1 >/dev/null
sleep 30
echo "$(date -u +%T) start api-1";       docker compose start api-1 >/dev/null
sleep 30
echo "$(date -u +%T) restart redis";     docker compose restart redis >/dev/null
sleep 20
echo "$(date -u +%T) redis back; waiting for k6"
wait $K6 || true
grep -E "messages_(sent|lost|duplicated|not_seen)|visitor_reconnects|http_req_failed|delivery_visitor|history in order" loadtest/results/drills-k6.txt
