import { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { Check, Row, useRun } from "./ui.jsx";

export default function Agents({ me }) {
  const [users, setUsers] = useState(null);
  const [inboxes, setInboxes] = useState([]);
  const [editing, setEditing] = useState(undefined);
  const run = useRun();

  const load = useCallback(() => run(async () => {
    const [u, i] = await Promise.all([api("GET", "/api/users"), api("GET", "/api/inboxes")]);
    setUsers(u);
    setInboxes(i);
  }), [run]);
  useEffect(() => { load(); }, [load]);

  if (editing !== undefined) {
    return <UserEditor user={editing} inboxes={inboxes} onDone={() => { setEditing(undefined); load(); }} />;
  }
  return (
    <>
      <button type="button" className="primary" onClick={() => setEditing(null)}>+ New agent</button>
      {(users || []).map((user) => {
        const access = user.role === "admin" || user.all_inboxes
          ? "all inboxes"
          : inboxes.filter((i) => user.inbox_ids.includes(i.id)).map((i) => i.name).join(", ") || "no inboxes";
        return (
          <div key={user.id} className="card">
            <h3>{user.name} ({user.role}){user.active ? "" : " - deactivated"}</h3>
            <p>{user.email} · {access} · {user.status}</p>
            <button type="button" onClick={() => setEditing(user)}>Edit</button>
            {user.id !== me.id && (
              <>
                {" "}
                <button type="button" onClick={() => run(async () => {
                  await api("PATCH", `/api/users/${user.id}`, { active: !user.active });
                  await load();
                })}>{user.active ? "Deactivate" : "Activate"}</button>{" "}
                <button type="button" onClick={() => run(async () => {
                  if (!window.confirm(`Delete ${user.name}? This cannot be undone.`)) return;
                  await api("DELETE", `/api/users/${user.id}`);
                  await load();
                })}>Delete</button>
              </>
            )}
          </div>
        );
      })}
    </>
  );
}

export function UserEditor({ user, inboxes, onDone }) {
  const [name, setName] = useState(user ? user.name : "");
  const [email, setEmail] = useState(user ? user.email : "");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState(user ? user.role : "agent");
  const [maxOpen, setMaxOpen] = useState(user ? user.max_open : 5);
  const [all, setAll] = useState(!!user && user.all_inboxes);
  const [picked, setPicked] = useState(new Set(user ? user.inbox_ids : []));
  const run = useRun();

  const submit = (e) => {
    e.preventDefault();
    run(async () => {
      const body = { name: name.trim(), role, all_inboxes: all, max_open: Number(maxOpen), inbox_ids: [...picked] };
      if (password) body.password = password;
      if (!user) body.email = email;
      await api(user ? "PATCH" : "POST", user ? `/api/users/${user.id}` : "/api/users", body);
      onDone();
    });
  };
  const toggle = (id, on) => {
    const next = new Set(picked);
    if (on) next.add(id); else next.delete(id);
    setPicked(next);
  };

  return (
    <form className="card" onSubmit={submit}>
      <h3>{user ? "Edit account" : "New account"}</h3>
      <Row label="Name"><input required value={name} onChange={(e) => setName(e.target.value)} /></Row>
      <Row label="Email">
        <input type="email" required disabled={!!user} value={email} onChange={(e) => setEmail(e.target.value)} />
      </Row>
      <Row label="Password">
        <input type="password" minLength={8} required={!user} autoComplete="new-password" value={password}
          placeholder={user ? "Leave empty to keep the current one" : "At least 8 characters"}
          onChange={(e) => setPassword(e.target.value)} />
      </Row>
      <Row label="Role">
        <select value={role} onChange={(e) => setRole(e.target.value)}>
          <option value="agent">agent</option>
          <option value="admin">admin</option>
        </select>
      </Row>
      <Row label="Most chats at once">
        <input type="number" min={1} max={100} value={maxOpen} onChange={(e) => setMaxOpen(e.target.value)} />
      </Row>
      <Check label="Access to all inboxes" checked={all} onChange={setAll} />
      <h4>Or only these inboxes</h4>
      {inboxes.map((i) => <Check key={i.id} label={i.name} checked={picked.has(i.id)} onChange={(on) => toggle(i.id, on)} />)}
      <p><button className="primary">Save</button> <button type="button" onClick={onDone}>Cancel</button></p>
    </form>
  );
}
