import { useCallback, useEffect, useRef, useState } from "react";
import { api, visitorName } from "../api.js";
import { useRun } from "./ui.jsx";

// Messages and staff-only events, merged in time order. Keyed by id, so a message that arrives
// both live and in a re-sync is shown once.
export function mergeTimeline(prev, items) {
  const byKey = new Map(prev.map((x) => [x.key, x]));
  for (const item of items) {
    const key = (item.body === undefined ? "e" : "m") + item.id;
    byKey.set(key, { ...item, key });
  }
  return [...byKey.values()].sort((a, b) => a.created_at - b.created_at || (a.seq || 0) - (b.seq || 0));
}

export default function ChatPane({ id, summary, live, onChange }) {
  const [chat, setChat] = useState(null);
  const [timeline, setTimeline] = useState([]);
  const [typing, setTyping] = useState(false);
  const [text, setText] = useState("");
  const [target, setTarget] = useState("");
  const [why, setWhy] = useState("");
  const msgId = useRef(null); // kept until the send works, so pressing Send again cannot duplicate
  const typedAt = useRef(0);
  const log = useRef(null);
  const run = useRun();

  const sync = useCallback(() => run(async () => {
    const [detail, messages] = await Promise.all([
      api("GET", `/api/conversations/${id}`), api("GET", `/api/conversations/${id}/messages`)]);
    setChat(detail);
    setTimeline((prev) => mergeTimeline(prev, [...messages, ...detail.events]));
    api("POST", `/api/conversations/${id}/read`).catch(() => {});
  }), [id, run]);

  useEffect(() => { sync(); }, [sync]);

  useEffect(() => {
    let timer;
    const off = live.subscribe((event) => {
      if (event.type === "ready" || event.type === "resync") return sync();
      if (event.conversation_id !== id) return;
      if (event.type === "conversation") sync(); // status, assignment or transfer changed
      else if (event.type === "message") {
        setTimeline((prev) => mergeTimeline(prev, [event.message]));
        setTyping(false);
        if (event.message.sender === "visitor") api("POST", `/api/conversations/${id}/read`).catch(() => {});
      } else if (event.type === "typing") {
        setTyping(true);
        clearTimeout(timer);
        timer = setTimeout(() => setTyping(false), 3000);
      }
    });
    return () => { off(); clearTimeout(timer); };
  }, [id, live, sync]);

  useEffect(() => { if (log.current) log.current.scrollTop = log.current.scrollHeight; }, [timeline, typing]);

  const change = (status) => run(async () => {
    await api("POST", `/api/conversations/${id}/status`, { status });
    await sync();
    onChange();
  });

  const transfer = () => run(async () => {
    if (!target) return;
    await api("POST", `/api/conversations/${id}/assign`, { user_id: Number(target), note: why });
    setTarget("");
    setWhy("");
    await sync();
    onChange();
  });

  const send = (e) => {
    e.preventDefault();
    if (!text.trim()) return;
    run(async () => {
      msgId.current = msgId.current || crypto.randomUUID();
      const message = await api("POST", `/api/conversations/${id}/messages`, { client_msg_id: msgId.current, body: text });
      msgId.current = null;
      setText("");
      setTimeline((prev) => mergeTimeline(prev, [message]));
    });
  };

  const onType = (e) => {
    setText(e.target.value);
    if (Date.now() - typedAt.current > 2000) {
      typedAt.current = Date.now();
      live.send({ type: "typing", conversation_id: id });
    }
  };

  if (!chat) return <p className="empty">Loading…</p>;
  const v = chat.visitor || {};
  const facts = [["Started", v.started && new Date(v.started * 1000).toLocaleString()], ["Page", v.page],
    ["Browser", v.browser], ["IP address", v.ip]].filter(([, value]) => value);
  const answers = chat.answers || (summary && summary.answers) || [];

  return (
    <>
      <h3>{visitorName({ id, answers })} · {chat.inbox || (summary && summary.inbox)}</h3>
      {answers.map((a) => <div key={a.label} className="answer">{a.label}: {a.value}</div>)}
      <div className="visitor">
        {facts.map(([label, value]) => <div key={label} className="answer">{label}: {value}</div>)}
      </div>
      <div className="controls">
        <div className="meta">
          <span className={"badge " + chat.status}>{chat.status}</span> Assigned to {chat.assignee || "nobody"}
        </div>
        {chat.status === "resolved"
          ? <button type="button" onClick={() => change("open")}>Reopen</button>
          : (
            <span>
              <button type="button" onClick={() => change("resolved")}>Resolve</button>{" "}
              {chat.status === "pending"
                ? <button type="button" onClick={() => change("open")}>Mark open</button>
                : <button type="button" onClick={() => change("pending")}>Mark pending</button>}
            </span>
          )}
        <div className="transfer">
          <select aria-label="Transfer to" value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">Transfer to...</option>
            {chat.can_take.filter((u) => u.id !== chat.assignee_id).map((u) => (
              <option key={u.id} value={u.id}>{u.name} ({u.role}, {u.status})</option>
            ))}
          </select>
          <input placeholder="Note for them (optional)" maxLength={500} value={why} onChange={(e) => setWhy(e.target.value)} />
          <button type="button" onClick={transfer}>Transfer</button>
        </div>
      </div>
      <div className="log" ref={log}>
        {timeline.map((item) => (item.body === undefined
          ? <div key={item.key} className="event">{item.text}</div>
          : (
            <div key={item.key} className={"msg " + item.sender}>
              <small>{item.sender_name}</small>
              <div>{item.body}</div>
            </div>
          )))}
      </div>
      <div className="note">{typing ? "Visitor is typing..." : ""}</div>
      <form className="reply" onSubmit={send}>
        <input placeholder="Reply..." maxLength={2000} value={text} onChange={onType} aria-label="Reply" />
        <button className="primary">Send</button>
      </form>
    </>
  );
}
