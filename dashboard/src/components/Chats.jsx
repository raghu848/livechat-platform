import { useEffect, useMemo, useRef, useState } from "react";
import { api, visitorName } from "../api.js";
import { throttled } from "../live.js";
import { useRun } from "./ui.jsx";
import ChatPane from "./ChatPane.jsx";

// Kept between tab switches, like the old dashboard.
const saved = { scope: "all", inbox_id: "", status: "" };

export default function Chats({ me, live }) {
  const [inboxes, setInboxes] = useState([]);
  const [filters, setFilters] = useState(saved);
  const [items, setItems] = useState(null);
  const [openId, setOpenId] = useState(null);
  const filtersRef = useRef(filters);
  const run = useRun();

  useEffect(() => { run(async () => setInboxes(await api("GET", "/api/inboxes"))); }, [run]);

  const load = useMemo(() => async () => {
    const query = new URLSearchParams(Object.entries(filtersRef.current).filter(([, v]) => v));
    await run(async () => setItems(await api("GET", "/api/conversations?" + query)));
  }, [run]);
  // Live events can arrive many times a second on a busy site: reload the list at most every 2 s.
  const refresh = useMemo(() => throttled(load), [load]);
  useEffect(() => () => refresh.cancel(), [refresh]);

  useEffect(() => {
    filtersRef.current = filters;
    Object.assign(saved, filters);
    load();
  }, [filters, load]);

  useEffect(() => live.subscribe((event) => {
    if (["ready", "resync", "conversation"].includes(event.type)) refresh();
    else if (event.type === "message" && event.message.sender === "visitor") refresh(); // unread counts
  }), [live, refresh]);

  const pick = (name) => (e) => setFilters({ ...filters, [name]: e.target.value });
  const open = items && items.find((c) => c.id === openId);

  return (
    <>
      <div className="filters">
        <select aria-label="Scope" value={filters.scope} onChange={pick("scope")}>
          <option value="all">All chats</option>
          <option value="mine">Mine</option>
          <option value="unassigned">Unassigned</option>
        </select>
        <select aria-label="Inbox" value={filters.inbox_id} onChange={pick("inbox_id")}>
          <option value="">Every inbox</option>
          {inboxes.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </select>
        <select aria-label="Status" value={filters.status} onChange={pick("status")}>
          <option value="">Any status</option>
          <option value="open">Open</option>
          <option value="pending">Pending</option>
          <option value="resolved">Resolved</option>
        </select>
      </div>
      <div className="chats">
        <div className="list">
          {items && !items.length && <p className="empty">No chats here yet.</p>}
          {(items || []).map((c) => (
            <button key={c.id} type="button" className={"item" + (c.id === openId ? " active" : "")}
              onClick={() => setOpenId(c.id)}>
              <span className="avatar">{visitorName(c).slice(0, 1).toUpperCase()}</span>
              <span className="who">
                <strong>{visitorName(c)}</strong>
                <small>{c.inbox} · {c.assignee || "Unassigned"}</small>
              </span>
              <span className={"badge " + c.status}>{c.status}</span>
              {/* Unread counts come from the server, so they survive a reload. */}
              {c.unread > 0 && c.id !== openId && <span className="badge new">{c.unread}</span>}
            </button>
          ))}
        </div>
        <div className="pane">
          {openId
            ? <ChatPane key={openId} id={openId} summary={open} me={me} live={live} onChange={refresh} />
            : <p className="empty">Select a conversation to start replying.</p>}
        </div>
      </div>
    </>
  );
}
