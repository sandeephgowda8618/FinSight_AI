"use client";

import {AlertSettings} from "./alerts";
import {useEffect,useState,useRef} from "react";

const labels={close:"Close (USD)",return_pct:"Daily return (%)",volume:"Volume",sma_gap_pct:"Gap to 5-day average (%)"};
const initial={name:"",logic:"all",conditions:[{metric:"return_pct",op:"gte",value:"0"}]};
const fmt=v=>v==null?"Unavailable":Number(v).toLocaleString("en-US",{maximumFractionDigits:6});

function Evidence({rule,metrics,flags}) {
  return <>
    <small>Match {rule.logic} conditions</small>
    {rule.conditions.map((c,i)=><div key={i} className="row">
      <span>{labels[c.metric]} {c.op==="gte"?"≥":"≤"} {c.value}</span>
      <strong>{fmt(metrics[c.metric])} · {flags[i]==null?"Missing":flags[i]?"Pass":"Fail"}</strong>
    </div>)}
  </>;
}

function Editor({screen,busy,save,run}) {
  const [draft,setDraft]=useState(screen?{name:screen.name,...screen.rules}:initial);
  const dirty=!screen||draft.name!==screen.name||draft.logic!==screen.rules.logic||
    JSON.stringify(draft.conditions)!==JSON.stringify(screen.rules.conditions);
  function change(i,fields){
    setDraft({...draft,conditions:draft.conditions.map((c,n)=>n===i?{...c,...fields}:c)});
  }
  return <>
    <form onSubmit={e=>{e.preventDefault();save(draft,screen);}}>
      <fieldset disabled={busy}><legend>{screen?"Version "+screen.version:"New screen"}</legend>
        <label>Screen name<input required maxLength={180} value={draft.name} onChange={e=>setDraft({...draft,name:e.target.value})}/></label>
        <label>Match<select value={draft.logic} onChange={e=>setDraft({...draft,logic:e.target.value})}>
          <option value="all">All conditions</option><option value="any">Any condition</option>
        </select></label>
        {draft.conditions.map((c,i)=><div className="actions" key={i}>
          <label>Metric {i+1}<select value={c.metric} onChange={e=>change(i,{metric:e.target.value})}>
            {Object.entries(labels).map(([k,v])=><option value={k} key={k}>{v}</option>)}
          </select></label>
          <label>Operator {i+1}<select value={c.op} onChange={e=>change(i,{op:e.target.value})}>
            <option value="gte">At least</option><option value="lte">At most</option>
          </select></label>
          <label>Threshold {i+1}<input required type="number" step="0.000001" value={c.value} onChange={e=>change(i,{value:e.target.value})}/></label>
          {draft.conditions.length>1&&<button type="button" aria-label={"Remove condition "+(i+1)} onClick={()=>setDraft({...draft,conditions:draft.conditions.filter((_,n)=>n!==i)})}>Remove</button>}
        </div>)}
        <div className="actions">
          <button type="button" disabled={draft.conditions.length>=6} onClick={()=>setDraft({...draft,conditions:[...draft.conditions,{metric:"close",op:"gte",value:"0"}]})}>Add condition</button>
          <button disabled={!dirty||!draft.name.trim()}>{screen?"Save changes":"Save screen"}</button>
        </div>
      </fieldset>
    </form>
    {screen&&<div className="actions">
      <button className="primary" disabled={busy||dirty} onClick={()=>run(screen)}>Run screen</button>
      <button disabled={busy||dirty} onClick={()=>save({...draft,name:(draft.name.slice(0,170)+" copy")})}>Clone screen</button>
    </div>}
    {screen&&dirty&&<small>Save changes before running or cloning.</small>}
  </>;
}

export default function Screens({api,workspace}) {
  const suffix="?workspace_id="+workspace;
  const [data,setData]=useState(null),[selected,setSelected]=useState("");
  const [result,setResult]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const pending=useRef(null);
  useEffect(()=>{
    let active=true;
    async function load(){
      const [screens,runs,signals,strategies,alerts]=await Promise.all(["/screens","/screen-runs","/signals","/backtest-runs","/alerts"].map(p=>api(p+suffix)));
      const latest=runs.length?await api("/screen-runs/"+runs[0].run_id+suffix):null;
      if(active){setData({screens,runs,signals,strategies,alerts});setSelected(screens[0]?.screen_id||"");setResult(latest);}
    }
    load().catch(()=>{if(active)setError("Cannot load screening. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,suffix]);
  async function perform(task){
    setBusy(true);setError("");
    try{await task();}catch(e){setError(e.message+" Check the screen name and version, or refresh to retry.");}
    finally{setBusy(false);}
  }
  function save(draft,screen){
    perform(async()=>{
      const saved=screen?await api("/screens/"+screen.screen_id+suffix,"PATCH",{...draft,version:screen.version}):await api("/screens"+suffix,"POST",draft);
      setData({...data,screens:await api("/screens"+suffix)});
      setSelected(saved.screen_id);
    });
  }
  function run({screen_id,version}){
    perform(async()=>{
      if(pending.current?.screen_id!==screen_id||pending.current?.version!==version) pending.current={screen_id,version,reference:crypto.randomUUID()};
      const {run_id}=await api("/screen-runs"+suffix,"POST",pending.current);
      const [detail,runs,signals]=await Promise.all(["/screen-runs/"+run_id,"/screen-runs","/signals"].map(p=>api(p+suffix)));
      setResult(detail);setData({...data,runs,signals});pending.current=null;
    });
  }
  function updateSignal(id,backtest){
    perform(async()=>{
      if(backtest){
        const {strategy_version_id}=await api("/backtest-runs/"+backtest+suffix);
        await api("/signals/runs"+suffix,"POST",{strategy_version_id});
      } else await api("/signals/"+id+"/acknowledge"+suffix,"POST");
      setData({...data,signals:await api("/signals"+suffix)});
    });
  }
  if(!data)return <p role="status">{error||"Loading screens…"}</p>;
  const screen=data.screens.find(s=>s.screen_id===selected);
  const params=result?.parameters;
  return <>
    {error&&<p role="alert">{error}</p>}
    <div className="columns">
      <section className="panel">
        <h2>Instrument screener</h2>
        <p>Scan the latest demo close. Each match creates a private research signal. No orders are placed.</p>
        <label>Saved screens<select disabled={busy} value={selected} onChange={e=>setSelected(e.target.value)}>
          <option value="">New screen</option>
          {data.screens.map(s=><option key={s.screen_id} value={s.screen_id}>{s.name} · v{s.version}</option>)}
        </select></label>
        <Editor key={selected+"-"+screen?.version} screen={screen} busy={busy} save={save} run={run}/>
        {screen&&<AlertSettings key={selected+"-alert-"+screen.version} screen={screen} api={api} suffix={suffix} alerts={data.alerts} busy={busy} perform={perform}
          refresh={async()=>setData({...data,alerts:await api("/alerts"+suffix)})}/>}
      </section>
      <section className="panel">
        <h2>Run history</h2>
        {result?<><label>Latest 50 runs<select disabled={busy} value={result.run_id} onChange={e=>{
          const id=e.target.value;
          perform(async()=>setResult(await api("/screen-runs/"+id+suffix)));
        }}>
          {data.runs.map(r=><option value={r.run_id} key={r.run_id}>{r.parameters.name} · v{r.parameters.version} · {new Date(r.created_at).toLocaleString()} · {r.run_id.slice(0,6)}</option>)}
        </select></label>
        <h3>{params.name} · {result.matches.length} {result.matches.length===1?"match":"matches"}</h3>
        <small>{params.day} UTC · Ranked by closing price</small>
        {result.matches.map(m=><div key={m.symbol}>
          <h3>{m.result_rank}. {m.symbol} · USD {fmt(m.metrics.close)}</h3>
          <Evidence rule={params} metrics={m.metrics} flags={m.matched_conditions.flags}/>
        </div>)}
        {!result.matches.length&&<p>No instruments matched {params.logic} conditions.</p>}
        {!!params.excluded.length&&<p>Missing data · {params.excluded.join(", ")}</p>}
        <small>Snapshot {result.data_snapshot_id}</small></>:<p>Run a saved screen to see ranked results.</p>}
      </section>
    </div>
    <section className="panel">
      <h2>Research signals</h2>
      {data.strategies.length?<form onSubmit={e=>{e.preventDefault();updateSignal(null,e.currentTarget.elements.strategy.value);}}>
        <label>Saved base strategy<select name="strategy" disabled={busy}>
          {data.strategies.map(({run_id,settings:s})=><option key={run_id} value={run_id}>{s.symbol} · {s.window} days · {s.end} · {run_id.slice(0,8)}</option>)}
        </select></label>
        <small>Evaluate the final close on the saved snapshot. A repeat keeps the original signal.</small>
        <button disabled={busy}>Evaluate strategy</button>
      </form>:<p>Save a backtest to evaluate its moving average rule.</p>}
      <small>Latest 100 signals · Observation dates refer to the demo. Generation times are local.</small>
      {data.signals.map(s=><details key={s.signal_id}>
        <summary>{s.explanation} · {s.direction} · {s.current_status}</summary>
        <p>Observed {s.observed_inputs.day} · Generated {new Date(s.generated_at).toLocaleString()}</p>
        {s.screen_run_id?<Evidence rule={s.triggering_rule} metrics={s.observed_inputs.metrics} flags={s.observed_inputs.flags}/>:
          <p>Close {fmt(s.observed_inputs.close)} USD · Average {fmt(s.observed_inputs.average)} USD</p>}
        <small>Signal {s.signal_id} · Snapshot {s.data_snapshot_id}</small>
        {s.current_status==="new"&&<button disabled={busy} onClick={()=>updateSignal(s.signal_id)}>Acknowledge</button>}
      </details>)}
    </section>
  </>;
}
