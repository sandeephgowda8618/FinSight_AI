"use client";

import { useEffect, useState } from "react";

const names = { database: "PostgreSQL", model: "Ollama", market: "Market data freshness", runs: "Completed runs" };
const defaults = Object.keys(names).map(key => ({key, wide:false}));

export default function Metrics({ api, summary }) {
  const [spaces, setSpaces] = useState([]);
  const [workspace, setWorkspace] = useState("");
  const [layout, setLayout] = useState(null);
  const [draft, setDraft] = useState(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const values = {
    database: summary.services.postgresql, model: summary.services.ollama,
    market: summary.market.freshness, runs: summary.runs.completed || 0,
  };

  useEffect(() => {
    let active = true;
    api("/workspaces").then(rows => {
      if (!active || !rows?.length) return;
      setSpaces(rows);
      setWorkspace(rows[0].workspace_id);
    }).catch(() => { if (active) setMessage("Workspace layouts unavailable."); });
    return () => { active = false; };
  }, [api]);

  useEffect(() => {
    if (!workspace) return;
    let active = true;
    setLayout(null);
    setMessage("");
    api("/dashboard/widgets?workspace_id=" + workspace)
      .then(data => { if (active) setLayout(data); })
      .catch(() => { if (active) setMessage("Could not load your layout. Showing defaults."); });
    return () => { active = false; };
  }, [api, workspace, reload]);

  async function save() {
    setBusy(true);
    try {
      setLayout(await api("/dashboard/layout","PUT",{...layout, widgets:draft}));
      setDraft(null);
      setMessage("Layout saved.");
    } catch {
      setMessage("Save failed. Retry or reload the saved layout to discard edits.");
    } finally { setBusy(false); }
  }

  function move(i, delta) {
    const next = [...draft];
    next.splice(i + delta, 0, ...next.splice(i, 1));
    setDraft(next);
  }

  const widgets = draft ?? layout?.widgets ?? defaults;
  return <>
    {spaces.length > 0 && <div className="actions layout-tools">
      <label>Layout workspace<select disabled={!!draft} value={workspace} onChange={e => setWorkspace(e.target.value)}>
        {spaces.map(w => <option key={w.workspace_id} value={w.workspace_id}>{w.name} ({w.slug})</option>)}
      </select></label>
      {layout && !draft && <button onClick={() => {setDraft(layout.widgets); setMessage("");}}>Customize layout</button>}
      {message && <button disabled={busy} onClick={() => {setDraft(null); setReload(n => n+1);}}>Reload saved layout</button>}
    </div>}
    {message && <p role="status">{message}</p>}
    {draft && <fieldset className="panel" disabled={busy}><legend>Customize metrics</legend>
      {draft.map(({key,wide},i) => <div key={key} className="row">
        <strong>{names[key]}</strong>
        <div className="actions">
          <button aria-label={"Move "+names[key]+" earlier"} disabled={!i} onClick={() => move(i,-1)}>Earlier</button>
          <button aria-label={"Move "+names[key]+" later"} disabled={i===draft.length-1} onClick={() => move(i,1)}>Later</button>
          <button aria-label={"Wide "+names[key]} aria-pressed={wide}
            onClick={() => setDraft(draft.map(w => w.key===key ? {...w,wide:!wide} : w))}>{wide?"Use single width":"Use double width"}</button>
          <button onClick={() => setDraft(draft.filter(w => w.key!==key))}>Remove {names[key]}</button>
        </div>
      </div>)}
      <div className="actions">
        {defaults.filter(w => !draft.some(item => item.key===w.key)).map(w =>
          <button key={w.key} onClick={() => setDraft([...draft,w])}>Add {names[w.key]}</button>)}
        <button onClick={() => setDraft(defaults)}>Restore defaults</button>
        <button onClick={() => {setDraft(null); setMessage("");}}>Cancel</button>
        <button onClick={save}>Save layout</button>
      </div>
    </fieldset>}
    <div className="metrics">{widgets.map(({key,wide}) =>
      <article key={key} className={wide?"wide":""}><small>{names[key]}</small>
        <strong>{String(values[key]).replaceAll("_"," ")}</strong></article>)}</div>
  </>;
}
