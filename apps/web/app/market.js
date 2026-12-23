"use client";

import {useEffect,useState,useRef} from "react";
import PriceHistory from "./price-history";

const timestamp=value=>value?new Date(value).toISOString().slice(0,16).replace("T"," ")+" UTC":"Unknown";
const value=(n,unit="")=>n==null?"Unavailable":Number(n).toFixed(2)+unit;

function FeedHistory({api,suffix,actions}){
  const [data,setData]=useState(null),[message,setMessage]=useState("");
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    let active=true;
    Promise.all(["/market-data/ingestion-runs","/data-quality/issues","/market-data/providers","/market-data/source-registry"]
      .map(path=>api(path+suffix))).then(([runs,issues,providers,sources])=>{
        if(active)setData({runs,issues,providers,sources});
      }).catch(()=>{if(active)setMessage("Feed history unavailable. Check permissions and refresh.");});
    return ()=>{active=false;};
  },[api,suffix]);
  async function verify(id){
    setBusy(true);setMessage("");
    try{
      const result=await api("/market-data/ingestion-runs/"+id+"/reconcile"+suffix,"POST");
      setMessage((result.verified?"Verified stored observations":"Mismatch detected")+" · "+result.snapshot_id);
    }catch{setMessage("Could not verify this batch.");}
    finally{setBusy(false);}
  }
  return <section className="panel">
    <h2>Ingestion and quality</h2>
    {message&&<p role="status">{message}</p>}
    {data&&<>
      {data.providers.map(p=><p key={p.provider_key}>{p.display_name} · {p.provider_status} · Last check {timestamp(p.last_health_check_at)}</p>)}
      {data.sources.map(s=><small key={s.source_key}>{s.source_key} · {s.licence_status.replaceAll("_"," ")}</small>)}
      <h3>Latest 25 ingestion attempts</h3>
      {!data.runs.length&&<p>No batches recorded yet.</p>}
      {data.runs.map(r=><details key={r.run_id}>
        <summary>{timestamp(r.started_at)} · {r.status}{r.replay?" · reused snapshot":""} · {r.rows_accepted} accepted</summary>
        <small>Batch {r.run_id} · {r.rows_received} received · {r.rows_rejected} rejected</small>
        <small>{r.data_snapshot_id?"Snapshot "+r.data_snapshot_id:"No snapshot published"}</small>
        {data.issues.filter(i=>i.run_id===r.run_id).map(i=><p key={i.issue_code}>{i.severity} · {i.issue_code.replaceAll("_"," ")} {i.issue_detail.symbol}</p>)}
        {r.status==="completed"&&actions.reconcile&&<button disabled={busy} onClick={()=>verify(r.run_id)}>Verify snapshot</button>}
      </details>)}
    </>}
  </section>;
}

export default function Market({api,workspace}){
  const suffix="?workspace_id="+workspace;
  const [snapshot,setSnapshot]=useState(""),[revision,setRevision]=useState(0);
  const [data,setData]=useState(null),[error,setError]=useState("");
  const [symbol,setSymbol]=useState(""),[filter,setFilter]=useState("");
  const [direction,setDirection]=useState("all"),[busy,setBusy]=useState(false);
  const reference=useRef(null);
  useEffect(()=>{
    let active=true;
    setData(null);setError("");
    api("/market/overview"+suffix+(snapshot?"&snapshot_id="+snapshot:"")).then(result=>{
      if(active)setData(result);
    }).catch(()=>{if(active)setError("Market unavailable. Check your workspace and refresh.");});
    return ()=>{active=false;};
  },[api,suffix,revision,snapshot]);
  async function replay(e){
    e.preventDefault();
    const code=e.currentTarget.elements.code.value.trim();
    e.currentTarget.reset();
    setBusy(true);setError("");
    try{
      reference.current??=crypto.randomUUID();
      const result=await api("/market-data/ingestion-runs"+suffix,"POST",{reference:reference.current},code?{"X-Step-Up-Code":code}:{});
      reference.current=null;
      if(result.status==="failed")setError("Replay rejected. Review the ingestion history.");
      else {setSnapshot("");setRevision(n=>n+1);}
    }catch{setError("Replay unavailable. Check provider status and administrator access.");}
    finally{setBusy(false);}
  }
  if(!data)return <p role={error?"alert":"status"}>{error||"Loading market…"}</p>;
  const s=data.snapshot;
  const rows=data.items.filter(i=>(i.symbol+" "+i.instrument_name).toLowerCase().includes(filter.toLowerCase().trim())&&
    (direction==="all"||(direction==="missing"&&i.price==null)||(direction==="up"&&Number(i.percent_change)>0)||(direction==="down"&&Number(i.percent_change)<0)));
  const selected=rows.find(i=>i.symbol===symbol)||rows[0];
  return <>
    {error&&<p role="alert">{error}</p>}
    {s?<><section className="panel">
      <div className="row"><h2>Market explorer</h2><span className="pill">Synthetic · USD · 1 day</span></div>
      <p>{s.source} · As of {timestamp(s.as_of_at)} · {data.age_days==null?"Unknown age":data.age_days+" days old"}</p>
      {s.provider_status==="degraded"&&<p role="alert">Last refresh failed. Showing the last validated data.</p>}
      <label>Data snapshot<select disabled={busy} value={snapshot} onChange={e=>setSnapshot(e.target.value)}>
        <option value="">Current snapshot</option>
        {data.snapshots.filter(v=>v.snapshot_status!=="current").map(v=><option key={v.data_snapshot_id} value={v.data_snapshot_id}>
          {timestamp(v.captured_at)} · {v.data_snapshot_id.slice(0,8)} · {v.snapshot_status}
        </option>)}
      </select></label>
      <small>Captured {timestamp(s.captured_at)} · Source v{s.source_version} · {s.record_count} observations · Snapshot {s.data_snapshot_id}</small>
      {s.parent_snapshot_id&&<small>Previous snapshot {s.parent_snapshot_id}</small>}
      <div className="actions">
        <label>Find instrument<input type="search" value={filter} onChange={e=>setFilter(e.target.value)}/></label>
        <label>Daily movers<select value={direction} onChange={e=>setDirection(e.target.value)}>
          <option value="all">All instruments</option><option value="up">Gainers</option>
          <option value="down">Decliners</option><option value="missing">Missing prices</option>
        </select></label>
      </div>
      <div className="market-grid">
        {rows.map(i=><button key={i.symbol} aria-pressed={selected===i} onClick={()=>setSymbol(i.symbol)}>
          <strong>{i.symbol} · {i.instrument_name}</strong>
          <span>{value(i.price," USD")} · {value(i.percent_change,"%")}</span>
          <small>{i.volume==null?"No volume data":"Volume "+Number(i.volume).toLocaleString("en-US")} · {timestamp(i.bar_time)}</small>
        </button>)}
      </div>
      {!rows.length?<p>No instruments match these filters.</p>:selected.price==null?<p>No valid price series for {selected.symbol}.</p>:
        <PriceHistory key={selected.symbol+s.data_snapshot_id} api={api} workspace={workspace} item={{...selected,data_snapshot_id:s.data_snapshot_id}}/>}
    </section>
    <FeedHistory key={revision} api={api} suffix={suffix} actions={data.actions}/></>:<p>No authorized demo snapshot available. Other workspaces and documents remain accessible.</p>}
    {data.actions.replay&&<section className="panel">
      <h2>Local provider replay</h2>
      <p>Validate and publish the built-in synthetic prices shared by all workspaces. Existing snapshots are retained.</p>
      <form className="actions" onSubmit={replay}>
        <label>Step-up code if MFA is enabled<input name="code" type="password" autoComplete="one-time-code" inputMode="numeric" maxLength={6}/></label>
        <button disabled={busy}>Replay demo feed</button>
      </form>
    </section>}
  </>;
}
