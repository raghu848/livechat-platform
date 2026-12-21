import { useCallback, useEffect, useRef, useState } from "react";
import { api, tokenStore } from "./api.js";
import { connectStaff } from "./live.js";
import Login from "./components/Login.jsx";
import Chats from "./components/Chats.jsx";
import Inboxes from "./components/Inboxes.jsx";
import Agents from "./components/Agents.jsx";
import { ErrorContext } from "./components/ui.jsx";

export default function App() {
  const [me, setMe] = useState(null);
  const [checking, setChecking] = useState(!!tokenStore.get());
  const [tab, setTab] = useState("chats");
  const [error, setError] = useState("");
  const listeners = useRef(new Set());
  const socket = useRef(null);

  const logout = useCallback(async (tellServer = true) => {
    // Stop new chats being given to someone who has left.
    if (tellServer) await api("PATCH", "/api/me/status", { status: "offline" }).catch(() => {});
    tokenStore.clear();
    socket.current?.close();
    socket.current = null;
    setMe(null);
  }, []);

  const loadMe = useCallback(async () => {
    try {
      setMe(await api("GET", "/api/me"));
    } catch {
      tokenStore.clear();
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => { if (tokenStore.get()) loadMe(); }, [loadMe]);

  useEffect(() => {
    if (!me) return undefined;
    socket.current = connectStaff(tokenStore.get, (event) => {
      if (event.type === "unauthorized") return logout(false);
      for (const fn of listeners.current) fn(event);
    });
    return () => socket.current?.close();
  }, [me?.id, logout]);

  const live = useRef({
    subscribe(fn) { listeners.current.add(fn); return () => listeners.current.delete(fn); },
    send(data) { socket.current?.send(data); },
  }).current;

  if (checking) return null;

  return (
    <ErrorContext.Provider value={setError}>
      <header className="topbar">
        <div className="brand"><span className="logo" />Live Chat</div>
        {me && (
          <nav>
            {[["chats", "Chats"], ["inboxes", "Inboxes"], ...(me.role === "admin" ? [["agents", "Agents"]] : [])]
              .map(([id, label]) => (
                <button key={id} type="button" className={tab === id ? "active" : ""}
                  onClick={() => { setError(""); setTab(id); }}>{label}</button>
              ))}
          </nav>
        )}
        <div className="account">
          {me && (
            <>
              <select aria-label="My status" value={me.status} onChange={async (e) => {
                const status = e.target.value;
                try {
                  await api("PATCH", "/api/me/status", { status });
                  setMe({ ...me, status });
                } catch (err) { setError(err.message); }
              }}>
                <option value="online">Online</option>
                <option value="busy">Busy</option>
                <option value="offline">Offline</option>
              </select>
              <span>{me.name} ({me.role})</span>
              <button type="button" className="ghost" onClick={() => logout()}>Log out</button>
            </>
          )}
        </div>
      </header>
      <div className="page">
        <div id="error" role="alert">{error}</div>
        {!me && <Login onLogin={loadMe} />}
        {me && tab === "chats" && <Chats me={me} live={live} />}
        {me && tab === "inboxes" && <Inboxes me={me} />}
        {me && tab === "agents" && me.role === "admin" && <Agents me={me} />}
      </div>
    </ErrorContext.Provider>
  );
}
