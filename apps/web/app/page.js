"use client";

import Dashboard from "./dashboard";
import { useCallback, useEffect, useState } from "react";

export default function HomePage() {
  const [apiBaseUrl, setApiBaseUrl] = useState("");
  const [user, setUser] = useState(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [challenge, setChallenge] = useState("");
  const [code, setCode] = useState("");
  const [message, setMessage] = useState("");
  const [mode, setMode] = useState("login");
  const [busy, setBusy] = useState(false);

  async function loadSession(apiUrl) {
    try {
      const response = await fetch(`${apiUrl}/auth/me`, { credentials: "include" });
      if (response.status === 401) { setUser(null); return; }
      if (!response.ok) throw new Error("Session lookup failed");
      setUser(await response.json());
    } catch {
      setUser(null);
      setMessage("Authentication service is unavailable.");
    }
  }

  useEffect(() => {
    fetch("/api/runtime-config")
      .then(async (response) => {
        if (!response.ok) throw new Error("Runtime configuration unavailable");
        const configuration = await response.json();
        setApiBaseUrl(configuration.apiBaseUrl);
        return loadSession(configuration.apiBaseUrl);
      })
      .catch(() => setMessage("Authentication service is unavailable."));
  }, []);

  async function signIn(event) {
    event.preventDefault();
    if (busy || !apiBaseUrl) return;
    setBusy(true);
    setMessage("");
    try {
      const path = challenge ? "/auth/mfa/verify" : "/auth/login";
      const response = await fetch(apiBaseUrl + path, {
        method: "POST", credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(challenge ? { challenge_token: challenge, code } : { email, password }),
      });
      setCode("");
      if (response.status === 401) {
        setMessage(challenge ? "Code invalid or expired. Retry or start over." : "Email or password is incorrect.");
        return;
      }
      if (response.status === 429) { setMessage("Too many attempts. Try again later."); return; }
      if (!response.ok) throw new Error("Sign-in failed");
      const result = await response.json();
      if (result.mfa_required) {
        if (!result.challenge_token) throw new Error("Missing challenge");
        setPassword("");
        setChallenge(result.challenge_token);
        return;
      }
      setChallenge("");
      setPassword("");
      await loadSession(apiBaseUrl);
    } catch {
      setMessage("Authentication service is unavailable.");
    } finally { setBusy(false); }
  }

  async function signOut() {
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(`${apiBaseUrl}/auth/logout`, { method: "POST", credentials: "include" });
      if (!response.ok) setMessage("Could not end the session. Try again.");
      else setUser(null);
    } catch {
      setMessage("Authentication service is unavailable.");
    } finally { setBusy(false); }
  }

  const expired = useCallback(() => {
    setUser(null); setMessage("Session expired. Sign in again.");
  }, []);

  function changeMode(next) {
    setPassword(""); setChallenge(""); setCode(""); setMessage(""); setMode(next);
  }

  async function recover(event) {
    event.preventDefault();
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    const asking = mode === "request";
    setBusy(true); setMessage("");
    try {
      const response = await fetch(apiBaseUrl + "/api/v1/auth/" + (asking ? "recovery-requests" : "password-resets"), {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(fields),
      });
      if (!response.ok) {
        setMessage(response.status === 400 ? "Code invalid or expired. Request another code." : "Check your details and try again.");
        return;
      }
      changeMode(asking ? "reset" : "login");
      setMessage(asking ? "If the account is eligible, check your email for a code." : "Password saved. Sign in to continue.");
    } catch { setMessage("Authentication service is unavailable."); }
    finally { setBusy(false); }
  }

  if (user) return <Dashboard base={apiBaseUrl} user={user} signOut={signOut} expired={expired}
    busy={busy} message={message} onProfile={setUser}/>;

  return (
    <main className="auth-shell">
      <section className="auth-card" aria-labelledby="page-title">
        <h1 id="page-title" className="brand"><span aria-hidden="true">↗</span> FinSight AI</h1>
        {mode === "login" ? <form onSubmit={signIn}>
          {challenge ? <>
            <h2>Verify your sign-in</h2>
            <label htmlFor="code">Authenticator code</label>
            <input id="code" name="code" inputMode="numeric" autoComplete="one-time-code"
              pattern="[0-9]{6}" maxLength={6} required autoFocus
              value={code} onChange={event => setCode(event.target.value)} />
            <button type="submit" aria-disabled={busy}>{busy ? "Verifying…" : "Verify"}</button>
            <button type="button" disabled={busy} onClick={() => {
              setChallenge(""); setCode(""); setMessage("");
            }}>Start over</button>
          </> : <>
          <h2>Sign in</h2>
          <label htmlFor="email">Email</label>
          <input id="email" name="email" type="email" autoComplete="username" required
            value={email} onChange={(event) => setEmail(event.target.value)} />
          <label htmlFor="password">Password</label>
          <input id="password" name="password" type="password" autoComplete="current-password"
            required value={password} onChange={(event) => setPassword(event.target.value)} />
          <button type="submit" disabled={!apiBaseUrl} aria-disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
          </>}
        </form> : <form key={mode} onSubmit={recover}>
          {mode === "request" ? <>
            <h2>Recover your account</h2>
            <label>Email<input type="email" autoComplete="email" name="email" required/></label>
            <button disabled={busy || !apiBaseUrl}>Request code</button>
          </> : <>
            <h2>Set your password</h2>
            <label>Invitation or recovery code<input type="password" autoComplete="off" name="code" required minLength={32} maxLength={128}/></label>
            <label>New password (12+ characters)<input type="password" name="new_password" autoComplete="new-password" required minLength={12} maxLength={1024}/></label>
            <button disabled={busy || !apiBaseUrl}>Save password</button>
          </>}
        </form>}
        {!challenge && <div className="actions">
          {mode === "login" ? <>
            <button className="link" disabled={busy} onClick={() => changeMode("request")}>Forgot password?</button>
            <button className="link" disabled={busy} onClick={() => changeMode("reset")}>Use a code</button>
          </> : <button className="link" disabled={busy} onClick={() => changeMode("login")}>Back to sign in</button>}
        </div>}
        <p className="message" role="status" aria-live="polite">{message}</p>
        <p className="onboarding-note">Accounts are provisioned by an administrator. Public registration is unavailable.</p>
      </section>
    </main>
  );
}
