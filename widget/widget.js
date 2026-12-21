/* Chat widget. Paste the snippet from the dashboard into any website's <head>. */
(() => {
  const script = document.currentScript;
  const key = script.dataset.widgetKey;
  const api = script.dataset.apiUrl.replace(/\/$/, "");
  const store = "livechat:" + key;
  const load = () => JSON.parse(localStorage.getItem(store) || "null") || { pending: [] };
  let state = load();
  const save = () => localStorage.setItem(store, JSON.stringify(state));

  // All text goes in through textContent / text nodes, so nothing from the chat can run as code.
  const el = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  };

  async function call(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    if (state.token) headers.Authorization = "Bearer " + state.token;
    const res = await fetch(api + path, { method, headers, body: body && JSON.stringify(body) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const error = new Error(Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join(", ") : data.detail);
      error.status = res.status;
      throw error;
    }
    return data;
  }

  const CSS = `
    * { box-sizing: border-box; font-family: "Segoe UI", system-ui, sans-serif; font-size: 14px; }
    .launcher { position: fixed; right: 20px; bottom: 20px; border: 0; border-radius: 99px; padding: 14px 22px;
      color: #fff; background: var(--color); font-weight: 600; cursor: pointer; z-index: 2147483000;
      box-shadow: 0 8px 24px rgba(0,0,0,.22); }
    .panel { position: fixed; right: 20px; bottom: 84px; width: 350px; max-width: calc(100vw - 40px); height: 500px;
      max-height: calc(100vh - 110px); display: flex; flex-direction: column; background: #fff; color: #1c2333;
      border-radius: 16px; overflow: hidden; z-index: 2147483000; box-shadow: 0 16px 48px rgba(0,0,0,.22); }
    [hidden] { display: none !important; }
    header { background: var(--color); color: #fff; padding: 18px; font-weight: 700; font-size: 16px; }
    .log { flex: 1; overflow-y: auto; padding: 14px; background: #f7f8fc; }
    .msg { margin: 8px 0; padding: 9px 13px; border-radius: 14px 14px 14px 4px; background: #fff; max-width: 82%;
      border: 1px solid #e5e8f0; white-space: pre-wrap; overflow-wrap: anywhere; width: fit-content; }
    .mine { background: var(--color); border-color: var(--color); color: #fff; margin-left: auto;
      border-radius: 14px 14px 4px 14px; }
    .note { color: #6b7488; padding: 2px 14px; min-height: 20px; font-size: 12px; }
    form { display: flex; gap: 8px; padding: 10px; border-top: 1px solid #e5e8f0; }
    form.pre { flex: 1; flex-direction: column; overflow-y: auto; border: 0; padding: 18px; }
    label { display: flex; flex-direction: column; gap: 4px; font-weight: 500; }
    input, select, textarea { width: 100%; padding: 10px 12px; border: 1px solid #d5d9e5; border-radius: 10px; }
    input:focus, select:focus, textarea:focus { outline: 2px solid var(--color); }
    button.send { border: 0; border-radius: 10px; padding: 10px 16px; color: #fff; background: var(--color);
      font-weight: 600; cursor: pointer; }
  `;

  async function start() {
    let config;
    try {
      config = await call("POST", "/api/widget/config", { key });
    } catch (e) {
      return console.warn("Live chat unavailable:", e.message);
    }

    const host = el("div");
    const root = host.attachShadow({ mode: "open" });
    const log = el("div", { className: "log" });
    const note = el("div", { className: "note" });
    const body = el("div", { style: "display:contents" });
    const panel = el("div", { className: "panel", hidden: true }, el("header", {}, config.name), body);
    const launcher = el("button", { className: "launcher", type: "button" }, "Chat with us");
    launcher.onclick = () => {
      panel.hidden = !panel.hidden;
      log.scrollTop = log.scrollHeight;
      if (!panel.hidden) { unread = 0; badge(); }
    };
    host.style.setProperty("--color", config.theme_color);
    root.append(el("style", {}, CSS), panel, launcher);
    document.body.append(host);

    let seen = new Set();
    let last = 0; // highest message number shown; numbers in a chat are 1, 2, 3... with no gaps
    let socket = null;
    let retry = 1000;
    let typingTimer;
    let unread = 0;

    function badge() {
      launcher.textContent = unread ? `Chat with us (${unread})` : "Chat with us";
    }

    function show(message) {
      if (seen.has(message.id)) return; // the same message can arrive twice after a reconnect
      seen.add(message.id);
      last = Math.max(last, message.seq);
      const mine = message.sender === "visitor";
      const node = el("div", { className: "msg" + (mine ? " mine" : "") }, message.body);
      node.dataset.seq = message.seq;
      // Keep the log in message order even if a live event overtakes a catch-up request.
      const after = [...log.children].find((n) => Number(n.dataset.seq || 0) > message.seq);
      log.insertBefore(node, after || null);
      log.scrollTop = log.scrollHeight;
      if (!mine) {
        note.textContent = "";
        if (panel.hidden) { unread += 1; badge(); }
      }
    }

    // Unsent messages stay in localStorage with their id, so a retry never creates a duplicate.
    let sending = false;
    async function flush() {
      if (sending) return;
      sending = true;
      try {
        while (state.pending.length) {
          try {
            show(await call("POST", "/api/widget/messages", state.pending[0]));
          } catch (e) {
            if (e.status !== 422) throw e;
          }
          state.pending.shift();
          save();
        }
        note.textContent = "";
      } catch (e) {
        if (e.status === 401) return restart();
        note.textContent = e.status === 429 ? e.message : "Offline. Will retry...";
        setTimeout(flush, 3000);
      } finally {
        sending = false;
      }
    }

    async function catchUp() {
      try {
        (await call("GET", "/api/widget/messages?after=" + last)).forEach(show);
      } catch (e) {
        if (e.status === 401) restart();
      }
    }

    function connect() {
      const ws = new WebSocket(api.replace(/^http/, "ws") + "/ws/visitor");
      socket = ws;
      ws.onopen = () => ws.send(JSON.stringify({ token: state.token }));
      ws.onmessage = async (event) => {
        const data = JSON.parse(event.data);
        if (data.type === "ready") {
          retry = 1000;
          await catchUp(); // anything sent while we were away
          flush();
        } else if (data.type === "message") {
          if (data.message.seq > last + 1) await catchUp(); // a gap: fetch what we missed first
          show(data.message);
        } else if (data.type === "resync") {
          await catchUp();
        } else if (data.type === "typing") {
          note.textContent = "Support is typing...";
          clearTimeout(typingTimer);
          typingTimer = setTimeout(() => { note.textContent = ""; }, 3000);
        }
      };
      ws.onclose = () => {
        if (ws !== socket) return;
        setTimeout(connect, retry + Math.random() * 500);
        retry = Math.min(retry * 2, 15000);
      };
    }

    function restart() {
      const old = socket;
      socket = null;
      if (old) old.close();
      state = { pending: [] };
      save();
      seen = new Set();
      last = 0;
      log.replaceChildren();
      showStart();
    }

    function showChat() {
      const input = el("input", { placeholder: "Type a message", maxLength: 2000 });
      const form = el("form", {}, input, el("button", { className: "send" }, "Send"));
      let typedAt = 0;
      input.oninput = () => {
        if (socket?.readyState === 1 && Date.now() - typedAt > 2000) {
          typedAt = Date.now();
          socket.send(JSON.stringify({ type: "typing" }));
        }
      };
      form.onsubmit = (event) => {
        event.preventDefault();
        if (!input.value.trim()) return;
        const id = crypto.randomUUID ? crypto.randomUUID()
          : "10000000-1000-4000-8000-100000000000".replace(/[018]/g, (c) =>
              (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16));
        state.pending.push({ client_msg_id: id, body: input.value });
        save();
        input.value = "";
        flush();
      };
      if (!log.childElementCount) log.append(el("div", { className: "msg" }, config.greeting));
      body.replaceChildren(log, note, form);
      connect();
    }

    async function createSession(answers) {
      state.token = null;
      const data = await call("POST", "/api/widget/sessions", { key, answers, page: location.href.slice(0, 500) });
      state = { token: data.token, pending: [] };
      save();
      showChat();
    }

    function showStart() {
      const error = el("div", { className: "note" });
      const inputs = config.form.map((field) => {
        let input;
        if (field.type === "dropdown") {
          input = el("select", {}, el("option", { value: "" }, "Choose..."),
            ...field.options.map((o) => el("option", { value: o }, o)));
        } else if (field.type === "textarea") {
          input = el("textarea", { rows: 3 });
        } else {
          input = el("input", { type: { email: "email", phone: "tel" }[field.type] || "text" });
        }
        input.required = field.required;
        return { id: field.id, input, label: el("label", {}, field.label + (field.required ? " *" : ""), input) };
      });
      const form = el("form", { className: "pre" }, el("div", {}, config.greeting),
        ...inputs.map((i) => i.label), error, el("button", { className: "send" }, "Start chat"));
      form.onsubmit = async (event) => {
        event.preventDefault();
        try {
          await createSession(Object.fromEntries(inputs.map((i) => [i.id, i.input.value])));
        } catch (e) {
          error.textContent = e.message;
        }
      };
      body.replaceChildren(form);
    }

    if (state.token) showChat();
    else showStart();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
