import { useState } from "react";
import { api, tokenStore } from "../api.js";
import { useRun } from "./ui.jsx";

export default function Login({ onLogin }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const run = useRun();
  const submit = (e) => {
    e.preventDefault();
    run(async () => {
      const data = await api("POST", "/api/login", { email, password });
      tokenStore.set(data.token);
      await onLogin();
    });
  };
  return (
    <form className="card narrow" onSubmit={submit}>
      <h2>Staff sign in</h2>
      <p className="muted">Reply to your website visitors.</p>
      <input type="email" placeholder="Email" required autoComplete="username"
        value={email} onChange={(e) => setEmail(e.target.value)} />
      <input type="password" placeholder="Password" required autoComplete="current-password"
        value={password} onChange={(e) => setPassword(e.target.value)} />
      <button className="primary">Log in</button>
    </form>
  );
}
