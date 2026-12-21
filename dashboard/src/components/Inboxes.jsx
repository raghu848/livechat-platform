import { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { Check, Row, useRun } from "./ui.jsx";

const FIELD_TYPES = ["text", "email", "phone", "dropdown", "textarea"];
let nextKey = 1;

export default function Inboxes({ me }) {
  const [inboxes, setInboxes] = useState(null);
  const [editing, setEditing] = useState(undefined); // undefined: list; null: new inbox; object: edit
  const [copied, setCopied] = useState(null);
  const run = useRun();
  const admin = me.role === "admin";

  const load = useCallback(() => run(async () => setInboxes(await api("GET", "/api/inboxes"))), [run]);
  useEffect(() => { load(); }, [load]);

  if (editing !== undefined) {
    return <InboxEditor box={editing} onDone={() => { setEditing(undefined); load(); }} />;
  }
  return (
    <>
      {admin && <button type="button" className="primary" onClick={() => setEditing(null)}>+ New inbox</button>}
      {inboxes && !inboxes.length && <p>No inboxes yet.</p>}
      {(inboxes || []).map((box) => (
        <div key={box.id} className="card">
          <h3>{box.name}{box.enabled ? "" : " (disabled)"}</h3>
          <p>{box.website_url}</p>
          {admin && (
            <>
              <p>Paste this inside the website&apos;s &lt;head&gt;:</p>
              <pre>{box.snippet}</pre>
              <button type="button" onClick={() => run(async () => {
                await navigator.clipboard.writeText(box.snippet);
                setCopied(box.id);
              })}>{copied === box.id ? "Copied" : "Copy snippet"}</button>{" "}
              <button type="button" onClick={() => run(async () => {
                const { demo_url } = await api("GET", "/api/settings");
                window.open(`${demo_url}/?key=${encodeURIComponent(box.widget_key)}`, "_blank", "noopener");
              })}>Open demo page</button>{" "}
              <button type="button" onClick={() => setEditing(box)}>Edit</button>{" "}
              <button type="button" onClick={() => run(async () => {
                await api("PATCH", `/api/inboxes/${box.id}`, { enabled: !box.enabled });
                await load();
              })}>{box.enabled ? "Disable" : "Enable"}</button>
            </>
          )}
        </div>
      ))}
    </>
  );
}

export function InboxEditor({ box, onDone }) {
  const v = box || { greeting: "Hello! How can we help?", theme_color: "#2563eb", auto_assign: true, form: [] };
  const [name, setName] = useState(v.name || "");
  const [url, setUrl] = useState(v.website_url || "");
  const [origins, setOrigins] = useState((v.allowed_origins || []).join("\n"));
  const [greeting, setGreeting] = useState(v.greeting);
  const [color, setColor] = useState(v.theme_color);
  const [auto, setAuto] = useState(v.auto_assign);
  const [prechat, setPrechat] = useState(!!v.prechat_enabled);
  const [fields, setFields] = useState(v.form.map((f) => ({ ...f, key: nextKey++, options: (f.options || []).join(", ") })));
  const run = useRun();

  const update = (key, patch) => setFields(fields.map((f) => (f.key === key ? { ...f, ...patch } : f)));
  const move = (i, by) => {
    const j = i + by;
    if (j < 0 || j >= fields.length) return;
    const next = [...fields];
    [next[i], next[j]] = [next[j], next[i]];
    setFields(next);
  };

  const submit = (e) => {
    e.preventDefault();
    run(async () => {
      await api(box ? "PATCH" : "POST", box ? `/api/inboxes/${box.id}` : "/api/inboxes", {
        name: name.trim(),
        website_url: url.trim(),
        allowed_origins: origins.split("\n").map((s) => s.trim()).filter(Boolean),
        greeting,
        theme_color: color,
        auto_assign: auto,
        prechat_enabled: prechat,
        form: fields.map((f) => ({
          id: f.id || null,
          label: (f.label || "").trim(),
          type: f.type || "text",
          required: !!f.required,
          options: f.type === "dropdown" ? f.options.split(",") : [],
        })),
      });
      onDone();
    });
  };

  return (
    <form className="card" onSubmit={submit}>
      <h3>{box ? "Edit inbox" : "New inbox"}</h3>
      <Row label="Name"><input required value={name} onChange={(e) => setName(e.target.value)} /></Row>
      <Row label="Website address">
        <input required placeholder="https://shop.example.com" value={url} onChange={(e) => setUrl(e.target.value)} />
      </Row>
      <Row label="Allowed origins (one per line)">
        <textarea rows={2} value={origins} onChange={(e) => setOrigins(e.target.value)} />
      </Row>
      <Row label="Greeting"><input value={greeting} onChange={(e) => setGreeting(e.target.value)} /></Row>
      <Row label="Theme colour"><input type="color" value={color} onChange={(e) => setColor(e.target.value)} /></Row>
      <Check label="Share new chats between agents automatically" checked={auto} onChange={setAuto} />
      <h4>Pre-chat form</h4>
      <Check label="Ask a few questions before the chat starts" checked={prechat} onChange={setPrechat} />
      {fields.map((f, i) => (
        <div key={f.key} className="field">
          <input placeholder="Question" maxLength={100} aria-label="Question" value={f.label || ""}
            onChange={(e) => update(f.key, { label: e.target.value })} />
          <select aria-label="Answer type" value={f.type || "text"} onChange={(e) => update(f.key, { type: e.target.value })}>
            {FIELD_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
          {f.type === "dropdown" && (
            <input placeholder="Options, comma separated" value={f.options}
              onChange={(e) => update(f.key, { options: e.target.value })} />
          )}
          <Check label="required" checked={!!f.required} onChange={(required) => update(f.key, { required })} />
          <button type="button" aria-label="Move up" onClick={() => move(i, -1)}>↑</button>
          <button type="button" aria-label="Move down" onClick={() => move(i, 1)}>↓</button>
          <button type="button" onClick={() => setFields(fields.filter((x) => x.key !== f.key))}>Remove</button>
        </div>
      ))}
      <button type="button" onClick={() => setFields([...fields, { key: nextKey++, label: "", type: "text", required: false, options: "" }])}>
        + Add question
      </button>
      <p><button className="primary">Save</button> <button type="button" onClick={onDone}>Cancel</button></p>
    </form>
  );
}
