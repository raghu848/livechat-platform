// One staff WebSocket for the whole dashboard. Components subscribe to its events.
// It reconnects by itself; after every (re)connect the server sends "ready" and screens re-sync,
// so nothing missed while disconnected is lost.
export function connectStaff(getToken, onEvent) {
  let ws = null;
  let stopped = false;
  let timer = null;

  const open = () => {
    ws = new WebSocket(location.origin.replace(/^http/, "ws") + "/ws/staff");
    ws.onopen = () => ws.send(JSON.stringify({ token: getToken() }));
    ws.onmessage = (event) => onEvent(JSON.parse(event.data));
    ws.onclose = (event) => {
      // 4401: the token is no longer valid (logged out, deactivated). Do not retry.
      if (!stopped && event.code !== 4401) timer = setTimeout(open, 2000);
      if (event.code === 4401) onEvent({ type: "unauthorized" });
    };
  };
  open();

  return {
    send(data) {
      if (ws && ws.readyState === 1) ws.send(JSON.stringify(data));
    },
    close() {
      stopped = true;
      clearTimeout(timer);
      if (ws) ws.close();
    },
  };
}

// Runs fn at most once every `gap` ms, never two at a time, and once more if asked while busy.
export function throttled(fn, gap = 2000) {
  let busy = false, again = false, last = 0, timer = null;
  const call = () => {
    if (busy) { again = true; return; }
    const wait = last + gap - Date.now();
    if (wait > 0) {
      if (!timer) timer = setTimeout(() => { timer = null; call(); }, wait);
      return;
    }
    busy = true;
    last = Date.now();
    Promise.resolve(fn()).finally(() => {
      busy = false;
      if (again) { again = false; call(); }
    });
  };
  call.cancel = () => clearTimeout(timer);
  return call;
}
