"use client";

import {useEffect,useRef,useState} from "react";

export default function StrategyLibrary({api,suffix,run,open,busy}){
  const [rows,setRows]=useState([]);
  const [id,setId]=useState("");
  const [pending,setPending]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const retry=useRef(null);
  const selected=rows.find(row=>row.version_id===id);
  const spec=selected?.definition.settings;
  const current=selected&&rows.find(row=>row.strategy_id===selected.strategy_id)===selected;
  const publishable=run?.assumptions.engine==="demo-sma-v2";
  useEffect(()=>{
    let active=true;
    api("/strategies"+suffix).then(items=>{
      if(active){setRows(items);setId(items[0]?.version_id||"");}
    }).catch(e=>{if(active)setError(e.message);});
    return ()=>{active=false;};
  },[api,suffix]);

  async function perform(task){
    setPending(true);setNotice("");setError("");
    try{await task();}
    catch(e){setError(e.message+" Check the version, data and permissions before retrying.");}
    finally{setPending(false);}
  }
  async function refresh(next){
    setRows(await api("/strategies"+suffix));setId(next);
  }
  function publish(name){
    perform(async()=>{
      const path=name?"/strategies":"/strategies/"+selected.strategy_id+"/versions";
      const result=await api(path+suffix,"POST",{run_id:run.run_id,...(name?{name}:{parent:id})});
      await refresh(result.version_id);
      setNotice("Published version "+result.number);
    });
  }
  function replay(){
    if(retry.current?.id!==id)retry.current={id,reference:crypto.randomUUID()};
    perform(async()=>{
      if(await open(null,{...spec,strategy_version_id:id,reference:retry.current.reference})){
        retry.current=null;
        setNotice("Replayed saved version "+selected.number);
      }
    });
  }
  function check(generate){
    perform(async()=>{
      const result=generate?await api("/signals/runs"+suffix,"POST",{strategy_version_id:id}):
        await api("/strategies/"+selected.strategy_id+"/readiness-checks"+suffix,"POST",{version_id:id});
      const point=result.point||result.observation;
      setNotice((generate?"Signal saved":"Ready for paper replay")+" · "+point.day+" · "+point.target+" · "+point.reason);
    });
  }
  function schedule(minutes){
    perform(async()=>{
      await api("/strategies/"+id+"/schedule"+suffix,"POST",{enabled:minutes>0,minutes});
      await refresh(id);
      setNotice(minutes?"Monitor enabled":"Monitor paused");
    });
  }
  return <section className="panel">
    <h2>Strategy library</h2>
    <p>Publish the selected saved simulation after reviewing its results. Form edits take effect only after running a new simulation.</p>
    <fieldset disabled={busy||pending}>
      <legend>Private paper strategies</legend>
      {publishable?<form className="actions" onSubmit={e=>{e.preventDefault();publish(e.currentTarget.elements.title.value);}}>
        <label>Strategy name<input required name="title" maxLength={100} pattern=".*\S.*"/></label>
        <button>Publish strategy</button>
        <small>Source {run.run_id.slice(0,8)} · {run.settings.symbol} · {run.settings.window} days</small>
      </form>:<p>Run a new simulation to publish a strategy.</p>}
      {selected&&<>
        <label>Saved strategy version<select value={id} onChange={e=>{setId(e.target.value);setNotice("");setError("");}}>
          {rows.map(row=><option key={row.version_id} value={row.version_id}>{row.name} · v{row.number} · {row.definition.symbol}</option>)}
        </select></label>
        <p>{spec.start} to {spec.end} · {spec.window}-day average · {spec.allocation_pct}% allocation · Stop {spec.stop_pct?spec.stop_pct+"%":"off"} · Holding limit {spec.max_days?spec.max_days+" closes":"off"}</p>
        <small>Version {id} · Snapshot {selected.definition.snapshot_id}</small>
        <div className="actions">
          <button onClick={()=>check(false)}>Check readiness</button>
          <button onClick={replay}>Replay saved version</button>
          <button onClick={()=>check(true)}>Generate paper signal</button>
          {current&&publishable&&<button onClick={()=>publish(null)}>Publish selected run as v{selected.number+1}</button>}
        </div>
        <h3>Scheduled observations</h3>
        <small>Every version has its own schedule. Scans require the latest demo date and use the current snapshot. The worker sends one private alert per version and snapshot. No orders are submitted.</small>
        <form className="actions" key={id+selected.minutes+selected.schedule_status} onSubmit={e=>{e.preventDefault();schedule(Number(e.currentTarget.elements.minutes.value));}}>
          <label>Monitor interval<select name="minutes" defaultValue={selected.schedule_status==="enabled"?selected.minutes:"0"}>
            <option value="0">Paused</option><option value="15">Every 15 minutes</option><option value="60">Hourly</option><option value="1440">Daily</option>
          </select></label>
          <button>Update monitor</button>
          <button type="button" onClick={()=>perform(()=>refresh(id))}>Refresh monitor</button>
        </form>
        <small>Schedule {selected.schedule_status||"not configured"}{selected.next_run_at?" · Next scan "+new Date(selected.next_run_at).toLocaleString():""}</small>
        {selected.latest_scan?.error&&<p>Last attempt · {selected.latest_scan.error==="data_unavailable"?"Data unavailable":"Access denied"} · {selected.latest_scan.failures} failed attempts</p>}
        {selected.latest_scan?.observation&&<p>Last observation · {selected.latest_scan.observation.day} · {selected.latest_scan.observation.target} · {selected.latest_scan.observation.reason}</p>}
      </>}
    </fieldset>
    {notice&&<p role="status">{notice}</p>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
