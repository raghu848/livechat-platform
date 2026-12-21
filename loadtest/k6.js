// Load test for the brief's performance targets. See loadtest/README.md for how to run it.
//
// - 50 agents log in, go online and keep a staff WebSocket open (10 inboxes, 5 agents each).
// - 1,000 visitors arrive at 20 per second: each starts a chat, opens a visitor WebSocket and sends
//   one message every 5 s (= 200 messages/s at full load) until the end.
// - Measured: REST latency, visitor -> agent delivery latency, errors, and for every visitor the
//   messages it sent vs. what came back live and what is stored (lost / duplicated).
import http from "k6/http";
import ws from "k6/ws";
import { check, sleep } from "k6";
import { Counter, Trend } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://localhost:8000";
const WS_BASE = BASE.replace(/^http/, "ws");
const ORIGIN = __ENV.ORIGIN || "http://localhost:8001";
const ADMIN_PASSWORD = __ENV.ADMIN_PASSWORD || "admin12345";
const VISITORS = Number(__ENV.VISITORS || 1000);
const AGENTS = Number(__ENV.AGENTS || 50);
const INBOXES = Number(__ENV.INBOXES || 10);
const ARRIVALS_PER_S = Number(__ENV.ARRIVALS_PER_S || 20);
const HOLD_S = Number(__ENV.HOLD_S || 600);          // full load lasts this long
const MESSAGE_EVERY_S = Number(__ENV.MESSAGE_EVERY_S || 5);
const RAMP_S = Math.ceil(VISITORS / ARRIVALS_PER_S);

const delivery = new Trend("delivery_visitor_to_agent_ms", true);
const sent = new Counter("messages_sent");
const lost = new Counter("messages_lost");             // acknowledged but not in the stored history
const duplicated = new Counter("messages_duplicated"); // stored more than once
const notLive = new Counter("messages_not_seen_by_visitor"); // neither live nor by catch-up
const chats = new Counter("chats_started");
const reconnects = new Counter("visitor_reconnects");

export const options = {
  setupTimeout: "5m",
  scenarios: {
    agents: {
      executor: "per-vu-iterations", exec: "agent", vus: AGENTS, iterations: 1,
      maxDuration: `${RAMP_S + HOLD_S + 120}s`,
    },
    visitors: {
      executor: "ramping-vus", exec: "visitor", startTime: "5s", startVUs: 0,
      stages: [{ duration: `${RAMP_S}s`, target: VISITORS }, { duration: `${HOLD_S + 60}s`, target: VISITORS }],
      gracefulRampDown: "60s", gracefulStop: "60s",
    },
  },
  thresholds: {
    "http_req_duration{kind:api}": ["p(95)<300"],
    delivery_visitor_to_agent_ms: ["p(95)<500"],
    http_req_failed: ["rate<0.005"],
    messages_lost: ["count==0"],
    messages_duplicated: ["count==0"],
  },
};

const json = (extra = {}) => ({ headers: { "Content-Type": "application/json", ...extra }, tags: { kind: "api" } });
const uuid = () => "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
  const r = (Math.random() * 16) | 0;
  return (c === "x" ? r : (r & 0x3) | 0x8).toString(16);
});

export function setup() {
  const login = (email, password) => http.post(`${BASE}/api/login`, JSON.stringify({ email, password }), json()).json("token");
  const admin = login("admin@example.com", ADMIN_PASSWORD);
  if (!admin) throw new Error("admin login failed (are the RATE_* limits raised? see loadtest/README.md)");
  const auth = { Authorization: `Bearer ${admin}` };
  const run = Date.now().toString(36);
  const inboxes = [];
  for (let i = 0; i < INBOXES; i++) {
    const r = http.post(`${BASE}/api/inboxes`, JSON.stringify({
      name: `Load ${run} #${i}`, website_url: ORIGIN, allowed_origins: [ORIGIN], auto_assign: true,
    }), json(auth));
    inboxes.push({ id: r.json("id"), key: r.json("widget_key") });
  }
  const agents = [];
  for (let i = 0; i < AGENTS; i++) {
    const email = `load-${run}-${i}@example.com`;
    http.post(`${BASE}/api/users`, JSON.stringify({
      email, name: `Load agent ${i}`, password: "load-test-pass", max_open: 100,
      inbox_ids: [inboxes[i % INBOXES].id],
    }), json(auth));
    const token = login(email, "load-test-pass");
    http.patch(`${BASE}/api/me/status`, JSON.stringify({ status: "online" }), json({ Authorization: `Bearer ${token}` }));
    agents.push(token);
  }
  return { inboxes, agents, endAt: Date.now() + (5 + RAMP_S + HOLD_S) * 1000 };
}

export function agent(data) {
  const token = data.agents[__VU - 1] || data.agents[(__VU - 1) % data.agents.length];
  ws.connect(`${WS_BASE}/ws/staff`, {}, (socket) => {
    socket.on("open", () => socket.send(JSON.stringify({ token })));
    socket.on("message", (raw) => {
      const event = JSON.parse(raw);
      if (event.type === "message" && event.message.sender === "visitor") {
        const at = Number(event.message.body.split(":")[1]);
        if (at) delivery.add(Date.now() - at);
      }
    });
    socket.setTimeout(() => socket.close(), Math.max(1000, data.endAt - Date.now() + 10000));
  });
}

export function visitor(data) {
  if (Date.now() > data.endAt - 10000) { sleep(1); return; }
  const inbox = data.inboxes[__VU % data.inboxes.length];
  const r = http.post(`${BASE}/api/widget/sessions`, JSON.stringify({ key: inbox.key, answers: {} }), json({ Origin: ORIGIN }));
  if (!check(r, { "chat started": (x) => x.status === 201 })) { sleep(1); return; }
  chats.add(1);
  const token = r.json("token");
  const headers = { Authorization: `Bearer ${token}`, Origin: ORIGIN };
  const mine = new Set();
  const echoed = new Set();

  // Like the real widget: unsent messages keep their client_msg_id and are retried, the socket
  // reconnects after a drop, and every (re)connect or "resync" catches up from the last seq seen.
  const pending = [];
  let lastSeq = 0;
  const flush = () => {
    while (pending.length) {
      const res = http.post(`${BASE}/api/widget/messages`, JSON.stringify(pending[0]), json(headers));
      if (res.status !== 201) return;
      mine.add(pending[0].body);
      sent.add(1);
      pending.shift();
    }
  };
  const catchUp = () => {
    const res = http.get(`${BASE}/api/widget/messages?after=${lastSeq}`, { headers, tags: { kind: "api" } });
    if (res.status !== 200) return;
    for (const m of res.json()) {
      lastSeq = Math.max(lastSeq, m.seq);
      if (mine.has(m.body)) echoed.add(m.body);
    }
  };
  while (Date.now() < data.endAt) {
    ws.connect(`${WS_BASE}/ws/visitor`, { headers: { Origin: ORIGIN } }, (socket) => {
      socket.on("open", () => socket.send(JSON.stringify({ token })));
      socket.on("message", (raw) => {
        const event = JSON.parse(raw);
        if (event.type === "ready" || event.type === "resync") {
          catchUp();
          if (event.type === "ready") {
            socket.setTimeout(function tick() {
              if (Date.now() > data.endAt) return socket.close();
              pending.push({ client_msg_id: uuid(), body: `lt:${Date.now()}:${uuid()}` });
              flush();
              socket.setTimeout(tick, MESSAGE_EVERY_S * 1000);
            }, Math.random() * MESSAGE_EVERY_S * 1000);
          }
        } else if (event.type === "message") {
          lastSeq = Math.max(lastSeq, event.message.seq);
          if (mine.has(event.message.body)) echoed.add(event.message.body);
        }
      });
      socket.setTimeout(() => socket.close(), Math.max(1000, data.endAt - Date.now() + 3000));
    });
    if (Date.now() < data.endAt) { reconnects.add(1); sleep(1 + Math.random() * 2); }
  }
  for (let i = 0; i < 5 && pending.length; i++) { flush(); if (pending.length) sleep(2); }
  catchUp();

  // Everything acknowledged must be stored exactly once, in order.
  let stored = [];
  for (let i = 0; i < 5; i++) {
    const res = http.get(`${BASE}/api/widget/messages`, { headers, tags: { kind: "api" } });
    if (res.status === 200) { stored = res.json(); break; }
    sleep(2);
  }
  const counts = {};
  for (const m of stored) counts[m.body] = (counts[m.body] || 0) + 1;
  for (const body of mine) {
    if (!counts[body]) lost.add(1);
    else if (counts[body] > 1) duplicated.add(counts[body] - 1);
    if (!echoed.has(body)) notLive.add(1);
  }
  const seqs = stored.map((m) => m.seq);
  check(seqs, { "history in order with no gaps": (s) => s.every((v, i) => v === i + 1) });
  sleep(HOLD_S + 120); // stay finished until the scenario ends
}
