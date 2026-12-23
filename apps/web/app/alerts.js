"use client";
import {useWorkspace, WorkspacePicker} from "./workspace-selection";

import {useEffect,useState} from "react";

const date=v=>new Date(v).toLocaleString();
const names={close:"Close USD",volume:"Volume",return_pct:"Daily return %",sma_gap_pct:"5-day average gap %"};
const intervals=[[0,"Manual runs only"],[15,"Every 15 minutes"],[60,"Hourly"],[1440,"Every 24 hours"]];

function Criteria({rule,observation}){
  return <div>
    <small>Match {rule.logic} conditions</small>
    {rule.conditions.map((c,i)=><div key={i} className="row">
      <span>{names[c.metric]} {c.op==="gte"?"≥":"≤"} {c.value}</span>
      {observation&&<strong>{observation.metrics[c.metric]==null?"Missing":Number(observation.metrics[c.metric]).toLocaleString("en-US",{maximumFractionDigits:6})}</strong>}
    </div>)}
  </div>;
}

export function AlertSettings({api,suffix,screen,alerts,refresh,busy,perform}){
  const existing=alerts.find(a=>!a.rule.workflow_id&&a.rule.screen_id===screen.screen_id&&a.rule.version===screen.version);
  function save(e){
    e.preventDefault();
    const form=new FormData(e.currentTarget);
    const minutes=Number(form.get("minutes"));
    perform(async()=>{
      if(existing)await api("/workflows/"+existing.workflow_id+"/schedules"+suffix,"POST",{minutes,enabled:form.has("enabled")});
      else await api("/alerts"+suffix,"POST",{screen_id:screen.screen_id,version:screen.version,minutes});
      await refresh();
    });
  }
  return <form onSubmit={save} key={existing?.alert_id||"new"}>
    <fieldset disabled={busy}>
      <legend>Alert for saved version {screen.version}</legend>
      <Criteria rule={screen.rules}/>
      <small>One in-app notification per matching instrument and snapshot. Editing this screen requires a new alert.</small>
      {existing&&<label className="choice"><input name="enabled" type="checkbox" defaultChecked={existing.enabled}/>Enable alert</label>}
      <label>Scan frequency<select name="minutes" defaultValue={existing?.minutes||0}>
        {intervals.map(([n,text])=><option key={n} value={n}>{text}</option>)}
      </select></label>
      <div className="actions"><button>{existing?"Update alert":"Create alert"}</button></div>
      {existing&&<p role="status">{!existing.enabled?"Alert disabled":!existing.minutes?"Manual alert active":existing.next_run_at?"Next scan due "+date(existing.next_run_at):"Schedule paused. Review settings to resume."}</p>}
      {existing?.last_run_at&&<small>Last scheduled scan {date(existing.last_run_at)}</small>}
      <small>Automatic scans require the operations worker. Due times are shown in your local time zone.</small>
    </fieldset>
  </form>;
}

function Inbox({api,workspace}){
  const [data,setData]=useState(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const suffix="?workspace_id="+workspace;
  useEffect(()=>{
    let active=true;
    Promise.all(["/alerts","/notifications","/signals"].map(p=>api(p+suffix))).then(([alerts,items,signals])=>{
      if(active)setData({alerts,items,signals});
    }).catch(()=>{if(active)setError("Alert history unavailable. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,suffix]);
  async function read(id){
    setBusy(true);setError("");
    try{
      const {read_at}=await api("/notifications/"+id+"/read"+suffix,"POST");
      setData({...data,items:data.items.map(n=>n.notification_id===id?{...n,read_at}:n)});
    }catch{setError("Unable to mark the notification read. Refresh to retry.");}
    finally{setBusy(false);}
  }
  if(!data)return <p>{error||"Loading alerts…"}</p>;
  const active=data.alerts.filter(a=>a.enabled&&!a.stale);
  const stale=data.alerts.filter(a=>a.enabled&&a.stale);
  return <>
    {error&&<p role="alert">{error}</p>}
    <div className="columns">
      <div>
        <h3>Active alerts · {active.length}</h3>
        {active.map(a=><details key={a.alert_id}>
          <summary>{a.rule.workflow_name||a.rule.name} · v{a.rule.version} · {a.next_run_at?"Due "+date(a.next_run_at):a.minutes?"Schedule paused":"Manual"}</summary>
          <Criteria rule={a.rule}/>
        </details>)}
        {stale.length>0&&<small>{stale.length} inactive after source changes. Review Screening or Workflows.</small>}
        {!active.length&&<small>Choose a saved screen in Screening to create an alert.</small>}
        <h3>Latest signals</h3>
        {data.signals.slice(0,4).map(s=><p key={s.signal_id}>{s.explanation} · {s.direction} · {s.current_status}</p>)}
        {!data.signals.length&&<small>No signals recorded.</small>}
      </div>
      <div>
        <h3>Notifications</h3>
        <small>Up to 100 items, unread first · {data.items.filter(n=>!n.read_at).length} unread shown</small>
        {data.items.map(n=><details key={n.notification_id}>
          <summary>{n.read_at?"Read":"Unread"} · {n.payload.rule.workflow_name||n.title} · {n.body}</summary>
          {n.payload.rule.strategy_version_id?<small>Paper signal · Version {n.payload.rule.strategy_version_id} · Close {Number(n.payload.observation.close)} USD</small>:<Criteria rule={n.payload.rule} observation={n.payload.observation}/>}
          <small>Observed {date(n.payload.observation.observed_at)} · Received {date(n.created_at)} · Snapshot {n.payload.snapshot_id}</small>
          {n.read_at?<small>Read {date(n.read_at)}</small>:<button disabled={busy} onClick={()=>read(n.notification_id)}>Mark read</button>}
        </details>)}
      </div>
    </div>
  </>;
}

export function AlertOverview({api, selection}){
  const {spaces, failed, id} = useWorkspace({api, ...selection});
  if(failed)return <p className="subtle">Workspace alerts unavailable.</p>;
  if(!spaces?.length)return null;
  return <section className="panel">
    <h2>Alerts and signals</h2>
    <WorkspacePicker label="Alert workspace" spaces={spaces} id={id} choose={selection.choose}/>
    <small>Synthetic observations only · Refresh to check for new results.</small>
    {id && <Inbox api={api} workspace={id} key={id}/>}
  </section>;
}
