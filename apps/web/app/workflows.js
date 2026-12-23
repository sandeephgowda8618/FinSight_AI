"use client";

import {useEffect,useRef,useState} from "react";

function Interval({minutes=0}){
  return <label>Run frequency<select name="minutes" defaultValue={minutes}>
    <option value="0">Manual only</option><option value="15">Every 15 minutes</option>
    <option value="60">Hourly</option><option value="1440">Every 24 hours</option>
  </select></label>;
}

function Digest({row}){
  const r=row.result;
  return <>
    <h3>{row.scheduled?"Scheduled":"Manual"} · {r.status}</h3>
    <small>{new Date(row.created_at).toLocaleString()} · Workflow v{row.version_number} · {row.duration_ms} ms · Run {row.workflow_run_id}</small>
    {r.reason?<p role="alert">{r.reason}</p>:<>
      <p>{r.watchlist_name} · {r.day} UTC · {r.symbols.join(", ")}</p>
      <strong>{r.matches.length} {r.matches.length===1?"match":"matches"} of {r.symbols.length} tracked</strong>
      {r.matches.map(m=><div key={m.symbol}>
        <h3>{m.symbol} · USD {Number(m.metrics.close).toFixed(2)}</h3>
        {row.rule.conditions.map((c,i)=><div className="row" key={i}>
          <span>{c.metric} {c.op==="gte"?"≥":"≤"} {c.value}</span>
          <strong>{m.flags[i]==null?"Missing":Number(m.metrics[c.metric]).toLocaleString("en-US",{maximumFractionDigits:6})+(m.flags[i]?" · Pass":" · Fail")}</strong>
        </div>)}
      </div>)}
      {!!r.excluded.length&&<p>Missing observations · {r.excluded.join(", ")}</p>}
      <small>Snapshot {r.snapshot_id}</small>
    </>}
    <small>Screen {row.rule.name} v{row.rule.version} · Match {row.rule.logic} · Workflow version {row.workflow_version_id}</small>
  </>;
}

function Configuration({api,suffix,flow,lists,screens,busy,perform,load}){
  const [preview,setPreview]=useState(null);
  function submit(e){
    e.preventDefault();
    const test=e.nativeEvent.submitter?.value==="test";
    const fields=Object.fromEntries(new FormData(e.currentTarget));
    const screen=screens.find(s=>s.screen_id===fields.screen_id);
    const sources={screen_id:screen.screen_id,watchlist_id:fields.watchlist_id,version:screen.version};
    perform(async()=>{
      setPreview(null);
      if(test){
        setPreview(await api("/workflows/preview"+suffix,"POST",sources));
      }else if(flow){
        await api("/workflows/"+flow.workflow_id+"/versions"+suffix,"POST",{...sources,expected_version_id:flow.workflow_version_id});
        await load(flow.workflow_id);
      }else{
        const saved=await api("/workflows"+suffix,"POST",{...sources,name:fields.name,minutes:Number(fields.minutes)});
        await load(saved.workflow_id);
      }
    });
  }
  return <form onSubmit={submit} onChange={()=>setPreview(null)}>
    <fieldset disabled={busy}><legend>{flow?"Edit workflow sources":"New workflow"}</legend>
      {!flow&&<label>Workflow name<input name="name" required maxLength={180}/></label>}
      <label>{flow?"Revised watchlist":"Source watchlist"}<select required name="watchlist_id" defaultValue={flow?.rule.watchlist_id||lists[0].watchlist_id}>
        <option disabled value="">Select a watchlist</option>
        {lists.map(l=><option key={l.watchlist_id} value={l.watchlist_id}>{l.name} · {l.items.length} tracked</option>)}
      </select></label>
      <label>{flow?"Revised screening rule":"Saved screening rule"}<select required name="screen_id" defaultValue={flow?.rule.screen_id||screens[0].screen_id}>
        <option disabled value="">Select a screen</option>
        {screens.map(s=><option key={s.screen_id} value={s.screen_id}>{s.name} · v{s.version}</option>)}
      </select></label>
      {!flow&&<Interval/>}
      <div className="actions">
        <button type="submit">{flow?"Publish version":"Create workflow"}</button>
        <button value="test" formNoValidate={!flow}>Test {flow?"revision":"configuration"}</button>
      </div>
      {preview&&<div role="status">
        <strong>Preview · {preview.matches.length} of {preview.symbols.length} matched</strong>
        <p>{preview.day} · {preview.matches.map(m=>m.symbol).join(", ")||"No matches"}</p>
        {!!preview.excluded.length&&<small>Missing data · {preview.excluded.join(", ")}</small>}
        <small>No run, signal or notification saved.</small>
      </div>}
    </fieldset>
  </form>;
}

function Versions({versions,flow,api,suffix,busy,perform,load}){
  function restore(rule){
    const {screen_id,watchlist_id,version}=rule;
    perform(async()=>{
      await api("/workflows/"+flow.workflow_id+"/versions"+suffix,"POST",{screen_id,watchlist_id,version,expected_version_id:flow.workflow_version_id});
      await load(flow.workflow_id);
    });
  }
  return <>
    <h3>Version history</h3>
    <small>Publishing or restoring switches the sources for future runs. Schedule settings stay unchanged.</small>
    {versions.map(v=><details key={v.workflow_version_id}>
      <summary>Version {v.version_number} · {v.rule.name} · {v.watchlist||"Deleted watchlist"}</summary>
      <small>{new Date(v.created_at).toLocaleString()} · Screen v{v.rule.version} · Match {v.rule.logic}</small>
      {v.rule.conditions.map((c,i)=><p key={i}>{c.metric} {c.op==="gte"?"≥":"≤"} {c.value}</p>)}
      {!v.available?<small>Source unavailable or changed.</small>:v.workflow_version_id!==flow.workflow_version_id&&
        <button disabled={busy} onClick={()=>restore(v.rule)}>Restore version {v.version_number} as new</button>}
    </details>)}
  </>;
}

export default function Workflows({api,workspace}){
  const suffix="?workspace_id="+workspace;
  const [data,setData]=useState(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const [index,setIndex]=useState(0);
  const pending=useRef(null);
  async function load(id,active=()=>true){
    const [flows,lists,screens]=await Promise.all(["/workflows","/watchlists","/screens"].map(p=>api(p+suffix)));
    const flow=flows.find(f=>f.workflow_id===id)||flows[0];
    const [rows,versions]=flow?await Promise.all(["runs","versions"].map(part=>api("/workflows/"+flow.workflow_id+"/"+part+suffix))):[[],[]];
    if(active){setData({flows,lists:lists.filter(l=>l.items.length),screens,flow,rows,versions});setIndex(0);}
  }
  useEffect(()=>{
    let active=true;
    load(null,()=>active).catch(()=>{if(active)setError("Workflows unavailable. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,suffix]);
  async function perform(task){
    setBusy(true);setError("");
    try{await task();}
    catch(e){setError(e.message+" Check the name, watchlist and screen version.");}
    finally{setBusy(false);}
  }
  if(!data)return <p role="status">{error||"Loading workflows…"}</p>;
  const {flow,flows,lists,screens,rows,versions}=data;
  const path=flow&&"/workflows/"+flow.workflow_id;
  const editor={api,suffix,lists,screens,busy,perform,load};
  function run(){
    perform(async()=>{
      if(pending.current?.id!==flow.workflow_id)pending.current={id:flow.workflow_id,reference:crypto.randomUUID()};
      await api(path+"/runs"+suffix,"POST",{reference:pending.current.reference});
      await load(flow.workflow_id);
      pending.current=null;
    });
  }
  function update(e){
    e.preventDefault();
    const fields=new FormData(e.currentTarget);
    perform(async()=>{
      await api(path+"/schedules"+suffix,"POST",{enabled:fields.has("enabled"),minutes:Number(fields.get("minutes"))});
      await load(flow.workflow_id);
    });
  }
  const invalid=flow&&(flow.stale||!flow.watchlist);
  return <>
    {error&&<p role="alert">{error}</p>}
    <div className="columns">
      <section className="panel">
        <h2>Watchlist research</h2>
        <p>Scan current watchlist members with a saved screen. Each run saves a digest. A match creates one in-app alert per instrument and snapshot for this workflow.</p>
        {lists.length&&screens.length?<Configuration {...editor}/>:<p>Add instruments to a watchlist and save a screen to create a workflow.</p>}
        <small>Scheduled scans require the operations worker. Publish a new version after changing a screen. No trading or external delivery.</small>
      </section>
      <section className="panel">
        <h2>Saved workflows</h2>
        {flow?<><label>Workflow<select value={flow.workflow_id} disabled={busy} onChange={e=>{const id=e.target.value;perform(()=>load(id));}}>
          {flows.map(f=><option value={f.workflow_id} key={f.workflow_id}>{f.name}</option>)}
        </select></label>
        <h3>Current version {flow.version_number}</h3>
        <p>{flow.watchlist||"Watchlist unavailable"} · {flow.rule.name} v{flow.rule.version}</p>
        {invalid?<p role="alert">Source changed or removed. Publish a revision to resume.</p>:<>
          <form key={flow.workflow_id} onSubmit={update}>
            <label className="choice"><input type="checkbox" name="enabled" defaultChecked={flow.enabled}/>Enable workflow</label>
            <Interval minutes={flow.minutes}/>
            <button disabled={busy}>Update schedule</button>
          </form>
          <small>{!flow.enabled?"Disabled":flow.next_run_at?"Next scan due "+new Date(flow.next_run_at).toLocaleString():flow.minutes?"Schedule paused. Review inputs and update to resume.":"Manual only"}</small>
          <button className="primary" disabled={!flow.enabled||busy} onClick={run}>Run workflow</button>
        </>}
        {lists.length>0&&screens.length>0&&<Configuration key={flow.workflow_version_id} {...editor} flow={flow}/>}
        <Versions versions={versions} flow={flow} api={api} suffix={suffix} busy={busy} perform={perform} load={load}/>
        <div className="row"><h3>Execution history</h3>
          <button disabled={busy} onClick={()=>perform(()=>load(flow.workflow_id))}>Refresh executions</button>
        </div>
        <small>{rows.length} recent · {rows.filter(r=>r.result.status==="failed").length} failed · {rows.filter(r=>r.result.status==="partial").length} partial</small>
        {rows.length?<><label>Latest 50 executions<select value={index} disabled={busy} onChange={e=>setIndex(Number(e.target.value))}>
          {rows.map((r,i)=><option key={r.workflow_run_id} value={i}>{new Date(r.created_at).toLocaleString()} · {r.result.status} · {r.workflow_run_id.slice(0,6)}</option>)}
        </select></label><Digest row={rows[index]}/></>:<p>No runs recorded yet.</p>}</>:<p>No workflows in this workspace.</p>}
      </section>
    </div>
  </>;
}
