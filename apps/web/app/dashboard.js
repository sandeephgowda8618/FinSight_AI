"use client";

import { useEffect, useState, useCallback, useRef } from "react";
import {AlertOverview} from "./alerts";
import Analytics from "./analytics";
import Watchlists from "./watchlists";
import Metrics from "./metrics";
import { Account, Administration, Workspaces } from "./management";

const date = value => new Date(value).toLocaleString();
const label = value => value.replaceAll("_", " ");

function Activity({ api, revision }) {
  const [items, setItems] = useState(null);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState(false);
  const [detail, setDetail] = useState(null);
  useEffect(() => {
    let active = true;
    let timer;
    async function refresh() {
      try {
        const rows = await api("/jobs?limit=6&offset=" + offset);
        if (!active) return;
        setError(false);
        setItems(rows);
        if (rows.some(row => ["queued","running","retry_wait"].includes(row.status))) {
          timer = setTimeout(refresh, 3000);
        }
      } catch { if (active) setError(true); }
    }
    refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [api, revision, offset]);

  useEffect(() => {
    let active = true;
    if (detail && items?.some(item => item.run_id === detail.run_id && item.status !== detail.status)) {
      Promise.all([api("/execution-runs/" + detail.run_id), api("/execution-runs/" + detail.run_id + "/events")])
        .then(([run, events]) => { if (active) setDetail({ ...run, events }); })
        .catch(() => { if (active) setError(true); });
    }
    return () => { active = false; };
  }, [items, api, detail?.run_id]);

  async function inspect(runId) {
    try {
      const [run, events] = await Promise.all([
        api("/execution-runs/" + runId), api("/execution-runs/" + runId + "/events"),
      ]);
      setDetail({ ...run, events });
    } catch { setError(true); }
  }

  return <section className="panel">
    <h2>Recent activity</h2>
    {error && <p role="alert">Could not refresh history. Try again.</p>}
    {!items && !error && <p>Loading activity…</p>}
    {items?.length === 0 && <p>No runs yet. Your model diagnostics will appear here.</p>}
    {items?.slice(0, 5).map(item => <div className="row" key={item.job_id}>
      <div><strong>Model diagnostic</strong><small>{date(item.created_at)}</small></div>
      <span className="pill">{label(item.status)}</span>
      <button onClick={() => inspect(item.run_id)}>Details</button>
    </div>)}
    {(offset > 0 || items?.length > 5) && <div className="actions">
      <button disabled={!offset} onClick={() => setOffset(offset - 5)}>Previous</button>
      <button disabled={items?.length !== 6} onClick={() => setOffset(offset + 5)}>Next</button>
    </div>}
    {detail && <div className="inset"><h3>Run details</h3><code>{detail.run_id}</code>
      <p>{label(detail.status)} · {detail.duration_ms ?? "—"} ms</p>
      {detail.events.map(event => <p key={event.event_id}>{date(event.occurred_at)} · {label(event.event_type)}</p>)}
      <button onClick={() => setDetail(null)}>Close details</button>
    </div>}
  </section>;
}

export default function Dashboard({ base, user, signOut, expired, message, busy, onProfile }) {
  const [page, setPage] = useState("Overview");
  const [selected, choose] = useState("");
  const selection = {selected, choose};
  const heading = useRef(null);
  const previous = useRef(page);
  const [lostAccess, setLostAccess] = useState(false);
  useEffect(() => {
    const title = document.title;
    document.title = page + " · FinSight AI";
    if (previous.current !== page) heading.current.focus();
    previous.current = page;
    return () => { document.title = title; };
  }, [page]);
  const [summary, setSummary] = useState(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  const api = useCallback(async (path, method = "GET", body, headers = {}) => {
    const url = path.startsWith("/auth/") ? path : "/api/v1" + path;
    const response = await fetch(base + url, {
      method, credentials: "include", cache: "no-store", signal: AbortSignal.timeout(path.startsWith("/conversations/") ? 330000 : path.startsWith("/documents") ? 120000 : 12000),
      headers: { ...(body ? { "Content-Type": "application/json" } : {}), ...headers },
      body: body instanceof File ? body : body ? JSON.stringify(body) : undefined,
    });
    if (response.status === 401) { expired(); throw new Error("Session expired. Sign in again."); }
    if (!response.ok) {
      const messages = {403: "Permission denied. If MFA is enabled, enter a fresh code.",
        404: "Record not available.", 409: "This change conflicts with an existing record.",
        413: "File exceeds the configured limit.", 415: "Choose a supported document type.",
        422: "Check the fields and try again.", 503: "Service unavailable. Try again later."};
      throw new Error(messages[response.status] || "Could not complete the request.");
    }
    if (response.headers.get("content-type")?.startsWith("application/x-ndjson")) return response;
    if (response.headers.get("content-disposition")?.startsWith("attachment") || response.headers.get("content-type")?.startsWith("text/csv")) return response.blob();
    return response.status === 204 ? null : response.json();
  }, [base, expired]);

  useEffect(() => {
    let active = true;
    api("/dashboard/summary").then(data => {
      if (active) { setSummary(data); setFailed(false); }
    }).catch(() => { if (active) { setSummary(null); setFailed(true); } });
    return () => { active = false; };
  }, [api, revision]);

  useEffect(() => {
    if (page === "Administration" && !summary?.can_configure) {
      setPage("Overview");
      setLostAccess(true);
    }
  }, [page, summary]);
  const pages = ["Overview", "Market", "Watchlists", "Analysis", "Performance", "Screening", "Workflows", "Backtests", "Documents", "Research", "Workspaces", "Account", ...(summary?.can_configure ? ["Administration"] : [])];
  return <div className="workspace">
    <a className="skip" href="#dashboard-heading">Skip to content</a>
    <header><div className="bar">
      <div className="brand"><span aria-hidden="true">↗</span> FinSight AI</div>
      <nav aria-label="Main">{pages.map(name => <button key={name} aria-current={name === page ? "page" : undefined}
        onClick={() => { setLostAccess(false); setPage(name); setRevision(n => n + 1); }}>{name}</button>)}</nav>
      <button className="exit" disabled={busy} onClick={signOut}>Sign out</button>
    </div></header>
    <main>
      <div className="row title"><div><small role="status">Signed in as {user.display_name} ({user.email})</small>
        <h1 id="dashboard-heading" tabIndex={-1} ref={heading}>{page}</h1></div>
        <button onClick={() => setRevision(n => n + 1)}>Refresh</button>
      </div>
      {message && <p role="alert">{message}</p>}
      {lostAccess && <p role="alert">Administration access could not be confirmed. Returned to Overview.</p>}
      {failed && <p role="alert">Overview unavailable. Refresh to retry.</p>}
      {page === "Overview" && <>
        {summary ? <>
          <Metrics api={api} summary={summary} />
          <p className="subtle">Service status checked {date(summary.observed_at)} · No market feed connected</p>
        </> : !failed && <p role="status">Checking services…</p>}
        <Activity api={api} revision={revision} />
        <AlertOverview selection={selection} api={api} key={revision}/>
      </>}
      {page === "Research" && <Analytics selection={selection} api={api} research key={revision} />}
      {page === "Documents" && <Analytics selection={selection} api={api} documents key={revision} />}
      {page === "Workflows" && <Analytics selection={selection} api={api} workflows key={revision} />}
      {page === "Screening" && <Analytics selection={selection} api={api} screens key={revision} />}
      {page === "Backtests" && <Analytics selection={selection} api={api} backtests key={revision} />}
      {page === "Performance" && <Analytics selection={selection} api={api} history key={revision} />}
      {page === "Analysis" && <Analytics selection={selection} api={api} key={revision} />}
      {page === "Market" && <Analytics selection={selection} api={api} market key={revision} />}
      {page === "Watchlists" && <Watchlists selection={selection} api={api} key={revision} />}
      {page === "Account" && <Account api={api} user={user} onProfile={onProfile} key={revision} />}
      {page === "Workspaces" && <Workspaces api={api} key={revision} />}
      {page === "Administration" && summary?.can_configure && <Administration api={api} key={revision} />}
    </main>
  </div>;
}
