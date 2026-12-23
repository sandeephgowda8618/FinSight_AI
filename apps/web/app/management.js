"use client";

import { useState, useEffect } from "react";

function useActions(api, paths) {
  const [data, setData] = useState({});
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [code, setCode] = useState("");
  const routes = paths.join(",");
  useEffect(() => {
    let active = true;
    for (const path of routes.split(",")) {
      api(path).then(value => {
        if (active) setData(prev => ({ ...prev, [path]: value }));
      }).catch(() => { if (active) setNotice("Some records could not be loaded. Refresh to retry."); });
    }
    return () => { active = false; };
  }, [api, routes, revision]);

  async function run(action, success) {
    if (busy) return;
    setBusy(true); setNotice("");
    try {
      await action(code ? { "X-Step-Up-Code": code } : {});
      setNotice(success);
      setRevision(n => n + 1);
    } catch (error) {
      setNotice(error instanceof TypeError ? "Service unavailable. Try again." : error.message);
    } finally { setBusy(false); setCode(""); }
  }
  const feedback = <div className="feedback">
    <label>Step-up code <small>Only if MFA is enabled</small>
      <input type="password" autoComplete="one-time-code" inputMode="numeric" maxLength={6}
        value={code} onChange={event => setCode(event.target.value)} /></label>
    <p role="status">{busy ? "Saving…" : notice}</p>
  </div>;
  return { data, run, busy, feedback };
}

function submit(fn) {
  return event => {
    event.preventDefault();
    const form = event.currentTarget;
    fn(Object.fromEntries(new FormData(form)), form);
  };
}

function Confirm({ label, action }) {
  const [open, setOpen] = useState(false);
  if (!open) return <button type="button" onClick={() => setOpen(true)}>{label}</button>;
  return <div className="actions">
    <button className="danger" type="button" onClick={() => { setOpen(false); action(); }}>Confirm {label.toLowerCase()}</button>
    <button type="button" onClick={() => setOpen(false)}>Cancel</button>
  </div>;
}

export function Account({ api, user, onProfile }) {
  const { data, run, busy, feedback } = useActions(api, [
    "/api-credentials", "/connections", "/privacy/requests", "/users/me/notification-preferences", "/users/me/audit-events", "/auth/sessions", "/users/me",
  ]);
  const [token, setToken] = useState("");
  return <>{feedback}<fieldset disabled={busy} className="columns">
    <section className="panel"><h2>Profile</h2>
      <form onSubmit={submit(body => run(async () => onProfile(await api("/users/me","PATCH",body)), "Profile updated."))}>
        <label>Display name<input name="display_name" required maxLength={160} defaultValue={user.display_name}/></label>
        {data["/users/me"] && <label>Session time zone<select name="timezone_name" defaultValue={data["/users/me"].timezone_name}>
          {["Asia/Kolkata","UTC","America/New_York","Europe/London"].map(zone => <option key={zone}>{zone}</option>)}
        </select></label>}
        <button>Save profile</button>
      </form>
      <h3>Active sessions</h3>
      {data["/auth/sessions"]?.map(item => <div key={item.session_id} className="row">
        <span>{item.is_current ? "This browser" : "Other session"}<small>{new Date(item.last_seen_at).toLocaleString(undefined,{timeZone:data["/users/me"]?.timezone_name,timeZoneName:"short"})}</small></span>
        {!item.is_current && <Confirm label="End session" action={() => run(() =>
          api("/auth/sessions/"+item.session_id,"DELETE"), "Session ended.")}/>}
      </div>)}
    </section>
    <section className="panel"><h2>API credentials</h2>
      <p>Read your profile only. New credentials expire in 30 days.</p>
      <form onSubmit={submit((body,form) => run(async headers => {
        const result = await api("/api-credentials","POST",body,headers);
        setToken(result.token); form.reset();
      }, "Credential created. Save it now."))}>
        <label>Credential label<input required name="label" maxLength={120}/></label>
        <button>Create credential</button>
      </form>
      {token && <div className="inset"><p>This token is shown once.</p><code>{token}</code>
        <button onClick={() => setToken("")}>Dismiss token</button></div>}
      {data["/api-credentials"]?.map(item => <div className="row" key={item.credential_id}>
        <span>{item.label}<small>{item.token_prefix}…</small></span>
        {item.revoked_at ? "Revoked" : <Confirm label="Revoke" action={() => run(async headers => {
          await api("/api-credentials/"+item.credential_id,"DELETE",{confirm:true},headers);
          setToken("");
        }, "Credential revoked.")}/>}
      </div>)}
    </section>
    <section className="panel"><h2>Read-only connections</h2>
      <p>Store a data source reference. No broker execution or market feed is enabled.</p>
      <form onSubmit={submit((body,form) => run(async headers => {
        try { await api("/connections","POST",body,headers); }
        finally { form.elements.secret_payload.value = ""; }
        form.reset();
      }, "Data connection saved."))}>
        <label>Connection name<input name="connection_name" required maxLength={160}/></label>
        <label>Provider secret<input type="password" name="secret_payload" autoComplete="off" required /></label>
        <button>Save connection</button>
      </form>
      {data["/connections"]?.map(item => <div className="row" key={item.connection_id}>
        <span>{item.connection_name}<small>{item.connection_status}</small></span>
        {item.connection_status === "active" && <Confirm label="Disconnect" action={() =>
          run(headers => api("/connections/"+item.connection_id,"DELETE",null,headers), "Connection revoked.")}/>}
      </div>)}
    </section>
    <section className="panel"><h2>Notification preferences</h2>
      <small>Applies to future in-app alerts across your workspaces. Scans, saved signals and existing notifications are unchanged.</small>
      {data["/users/me/notification-preferences"]&&<form onSubmit={submit(body=>run(()=>api("/users/me/notification-preferences","PUT",{
        screen_match:!!body.screen_match,paper_signal:!!body.paper_signal
      }),"Notification preferences saved."))}>
        {[["screen_match","Screen and watchlist matches"],["paper_signal","Paper strategy signals"]].map(([key,label])=>
          <label className="row" key={key}>{label}<input name={key} type="checkbox" defaultChecked={data["/users/me/notification-preferences"][key]}/></label>)}
        <button>Save notification preferences</button>
      </form>}
    </section>
    <section className="panel"><h2>Privacy requests</h2>
      <p>Requests require operator review. Audit records and run history are preserved. A request alone does not delete data.</p>
      <small>Account exports contain your current profile, time zone and notification settings only. After approval you have 24 hours to download the file.</small>
      <div className="actions">{[["Request export","data-exports"],["Request deletion","deletion-requests"]].map(([label,path]) =>
        <Confirm key={path} label={label} action={() => run(headers => api("/privacy/"+path,"POST",{confirm:true},headers),
          "Request submitted for review.")}/>)}</div>
      {data["/privacy/requests"]?.map(item => <div key={item.request_id} className="inset">
        <p>{item.kind} · {item.status.replaceAll("_"," ")}</p>
        <small>Requested {new Date(item.requested_at).toLocaleString()} · {item.request_id}</small>
        {item.expires_at&&["queued","ready"].includes(item.status)&&<>
          <small>Approved · Available until {new Date(item.expires_at).toLocaleString()}</small>
          <Confirm label="Download profile" action={()=>run(async headers=>{
            const file=await api("/privacy/requests/"+item.request_id+"/download","POST",{confirm:true},headers);
            const link=document.createElement("a");
            link.href=URL.createObjectURL(file);link.download="account-profile.json";link.click();
            setTimeout(()=>URL.revokeObjectURL(link.href),10000);
          },"Profile download requested.")}/>
        </>}
      </div>)}
    </section>
    <section className="panel"><h2>Recent account events</h2>
      {data["/users/me/audit-events"]?.slice(0,10).map((item,i) =>
        <p key={i}>{item.action_key} · {item.outcome}<small>{new Date(item.occurred_at).toLocaleString()}</small></p>)}
    </section>
  </fieldset></>;
}

export function Workspaces({ api }) {
  const { data, run, busy, feedback } = useActions(api, ["/workspaces"]);
  const [members, setMembers] = useState({});
  async function load(id) {
    const result = await api("/workspaces/"+id+"/members");
    setMembers(prev => ({ ...prev, [id]: result }));
  }
  return <>{feedback}<fieldset disabled={busy} className="columns">
    <section className="panel"><h2>Create workspace</h2>
      <form onSubmit={submit((body, form) => run(async () => {
        await api("/workspaces","POST",body); form.reset();
      }, "Workspace created."))}>
        <label>Name<input name="name" required maxLength={160}/></label>
        <label>Unique slug<input name="slug" required placeholder="research-team" pattern="[a-z0-9][a-z0-9\-]{0,178}[a-z0-9]"/></label>
        <button>Create workspace</button>
      </form>
    </section>
    {data["/workspaces"]?.map(w => {
      const id = w.workspace_id;
      return <section className="panel" key={id}><h2>{w.name}</h2><small>{w.role_key.replaceAll("_"," ")}</small>
        {w.role_key === "workspace_admin" && <>
          <form onSubmit={submit((body, form) => run(async headers => {
            await api("/workspaces/"+id+"/members","POST",body,headers); form.reset(); await load(id);
          }, "Membership saved."))}>
            <label>Member email<input name="email" required type="email"/></label>
            <label>Role<select name="role"><option value="standard_user">Standard user</option>
              <option value="operator">Operator</option>{w.is_owner && <option value="workspace_admin">Workspace administrator</option>}
            </select></label>
            <button>Add or update member</button>
          </form>
          <button onClick={() => run(() => load(id),"Members loaded.")}>View members</button>
          {members[id]?.map(m => <div key={m.user_id} className="row">
            <span>{m.display_name}<small>{m.role_key.replaceAll("_"," ")}</small></span>
            <Confirm label="Remove" action={() => run(async headers => {
              await api("/workspaces/"+id+"/members/"+m.user_id,"DELETE",null,headers); await load(id);
            }, "Member removed.")}/>
          </div>)}
        </>}
      </section>;
    })}
  </fieldset></>;
}

export function Administration({ api }) {
  const { data, run, busy, feedback } = useActions(api, [
    "/settings/models","/settings/config-versions","/admin/privacy-requests","/admin/audit-events",
  ]);
  const [origin, setOrigin] = useState("");
  const [models, setModels] = useState([]);
  const config = data["/settings/models"];
  return <>{feedback}<fieldset disabled={busy} className="columns">
    <section className="panel"><h2>Model configuration</h2>
      <p>Default model · {config?.active?.model || "Not configured"}</p>
      <label>Approved Ollama service<select value={origin} onChange={e => {setOrigin(e.target.value); setModels([]);}}>
        <option value="">Choose service</option>
        {config?.origins.map(url => <option key={url}>{url}</option>)}
      </select></label>
      <button disabled={!origin} onClick={() => run(async () => {
        setModels([]); setModels((await api("/settings/models?origin="+encodeURIComponent(origin))).models);
      }, "Discovery complete.")}>Discover models</button>
      {models.length > 0 && <form onSubmit={submit(({model,temperature,top_p,max_tokens}) => run(headers =>
        api("/settings/models","PATCH",{model,origin,parameters:{temperature:+temperature,top_p:+top_p,max_tokens:+max_tokens}},headers),
        "Draft saved. Activate it when ready."))}>
        <label>Model<select name="model">{models.map(m => <option key={m}>{m}</option>)}</select></label>
        <label>Temperature<input name="temperature" type="number" min="0" max="2" step="0.01" defaultValue="0.2" required/></label>
        <label>Top P<input name="top_p" type="number" min="0.01" max="1" step="0.01" defaultValue="0.9" required/></label>
        <label>Output tokens<input name="max_tokens" type="number" min="1" max="4096" defaultValue="256" required/></label>
        <button>Save draft</button>
      </form>}
      {config?.active && <button onClick={() => run(headers => api("/settings/models/test","POST",
        {origin:config.active.origin,version_id:config.active.version_id},{...headers,"Idempotency-Key":crypto.randomUUID()}),
        "Test queued. Check activity in Overview.")}>Test active model</button>}
    </section>
    <section className="panel"><h2>Configuration history</h2>
      {data["/settings/config-versions"]?.map(v => <div className="row" key={v.version_id}>
        <span>{v.model} · v{v.version_number}<small>{new Date(v.created_at).toLocaleString()}</small></span>
        {v.is_active ? "Active" : <Confirm label="Activate" action={() => run(headers =>
          api("/settings/models/activate","POST",{version_id:v.version_id},headers), "Configuration activated.")}/>}
      </div>)}
    </section>
    <section className="panel"><h2>Invite an analyst</h2>
      <form onSubmit={submit((body,form) => run(async headers => {
        await api("/admin/invitations","POST",body,headers); form.reset();
      }, "Invitation accepted for delivery."))}>
        <label>Full name<input name="display_name" required maxLength={160}/></label>
        <label>Invitation email<input name="email" required type="email"/></label>
        <button>Send invitation</button>
      </form>
    </section>
    <section className="panel"><h2>Privacy review</h2>
      <p>Review legal holds, ownership, retention and backups before approving. Export approval permits a 24-hour owner download of profile and notification settings. Deletion approval records a decision only.</p>
      {data["/admin/privacy-requests"]?.map(r => <div key={r.request_id} className="inset">
        <strong>{r.kind} · {new Date(r.requested_at).toLocaleString()}</strong><small>Account {r.user_id} · Request {r.request_id}</small>
        <div className="actions">{["approve","reject"].map(action => <Confirm key={action} label={action}
          action={() => run(headers => api("/admin/privacy-requests/"+r.request_id+"/review","POST",
            {confirm:true,decision:action},headers), "Decision recorded.")}/>)}</div>
      </div>)}
    </section>
    <section className="panel"><h2>Security events</h2>
      {data["/admin/audit-events"]?.slice(0,20).map(event => <p key={event.audit_event_id}>
        {event.action_key} · {event.outcome}<small>{new Date(event.occurred_at).toLocaleString()} · {event.actor_user_id || "No authenticated actor"}</small>
      </p>)}
    </section>
  </fieldset></>;
}
