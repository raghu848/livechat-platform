# Load test (k6)

`k6.js` reproduces the brief's targets:
- 50 agents with a staff WebSocket each, spread over 10 inboxes;
- 1,000 visitors arriving at 20 per second, each with a visitor WebSocket;
- one message every 5 s per visitor, which is 200 messages/s at full load;
- full load held for 10 minutes.

It measures REST latency and visitor-to-agent delivery latency. For every visitor it also checks:
- every acknowledged message is stored exactly once;
- every message came back live on the visitor's own socket;
- the history is numbered 1, 2, 3… with no gaps.

## Run it

Every simulated visitor comes from the same IP address, so raise the per-IP limits first. They are
only raised for this run.

```bash
RATE_LOGIN_PER_MIN=100000 RATE_SESSIONS_PER_MIN=100000 docker compose up -d
docker compose --profile load run --rm k6
```

The summary prints at the end and is also saved to `loadtest/results/summary.json`. For a shorter run,
set the knobs (all optional):

```bash
docker compose --profile load run --rm -e VISITORS=200 -e HOLD_S=60 k6
```

`VISITORS`, `AGENTS`, `INBOXES`, `ARRIVALS_PER_S`, `HOLD_S` and `MESSAGE_EVERY_S` are read from the
environment. The thresholds in the script are the brief's targets, so k6 exits non-zero if one is
missed.

## Failure drills (run while the load test is going)

```bash
docker compose kill api-1      # clients reconnect to api-2; check messages_lost == 0 at the end
docker compose start api-1
docker compose restart redis   # the system recovers on its own; clients get a "resync" and catch up
```

The results and notes are in [RESULTS.md](RESULTS.md).
