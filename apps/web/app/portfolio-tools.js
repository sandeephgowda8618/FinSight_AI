"use client";

import {useEffect,useRef,useState} from "react";

const money=n=>Number(n).toLocaleString("en-US",{style:"currency",currency:"USD"});
const pct=n=>Number(n).toFixed(2)+"%";
const header="reference,day,kind,symbol,quantity,amount";

function download(blob,name){
  const link=document.createElement("a");
  link.href=URL.createObjectURL(blob);
  link.download=name;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),10000);
}

export function ActivityImport({api,path,day,busy,setBusy,refresh}){
  const [file,setFile]=useState(null);
  const [preview,setPreview]=useState(null);
  const [error,setError]=useState("");
  function example(){
    const sample=[header,crypto.randomUUID()+","+day+",deposit,,,250",crypto.randomUUID()+","+day+",buy,DEMOA,1,"];
    download(new Blob([sample.join("\n")+"\n"],{type:"text/csv"}),"activity-template.csv");
  }
  async function submit(){
    setError("");setBusy(true);
    try {
      if(!file.size||file.size>32768)throw Error("Use a nonempty CSV up to 32 KiB.");
      const result=await api(path,"POST",{csv_text:await file.text(),preview:preview?.preview});
      if(result.committed)refresh();
      else setPreview(result);
    } catch(e){
      setPreview(null);
      setError(e.message+" Check the ledger before retrying. Verify unique references, available cash, units and dates.");
    } finally {setBusy(false);}
  }
  return <fieldset disabled={busy}>
    <legend>Import historical activity</legend>
    <small>UTF-8 CSV · Up to 100 rows in date order from {day}. Keep each transaction’s UUID when retrying. Use units for buys and sells, USD amounts for other activity.</small>
    <div className="actions">
      <button type="button" onClick={example}>Download sample CSV</button>
      <label>Activity CSV<input type="file" accept=".csv,text/csv" onChange={e=>{setFile(e.target.files[0]);setPreview(null);setError("");}}/></label>
      <button disabled={!file||!!preview} onClick={submit}>Preview import</button>
    </div>
    {preview&&<>
      <h3>Review {preview.rows.length} activities</h3>
      {preview.rows.map((r,i)=><div className="row" key={i}><span>{r.day} · {r.kind} {r.symbol}</span>
        {r.quantity&&<span>{r.quantity} units</span>}<strong>{money(r.amount)}</strong></div>)}
      <p>Projected {preview.day} close · Cash {money(preview.cash)} · Equity {money(preview.equity)}</p>
      <p>{Object.entries(preview.holdings).map(([s,n])=>s+" × "+Number(n)).join(", ")||"Cash only"}</p>
      <div className="actions"><button onClick={submit}>Confirm import</button><button onClick={()=>setPreview(null)}>Cancel preview</button></div>
    </>}
    {error&&<p role="alert">{error}</p>}
  </fieldset>;
}

function Results({report}){
  const {base,tests}=report;
  return <>
    <h3>Saved close · {base.end}</h3>
    <small>{base.model} · Revision {base.revision} · Snapshot {base.snapshot_id}</small>
    <p>Equity {money(base.equity)} · Cash {money(base.cash)} · Return {pct(base.portfolio_pct)} · {base.benchmark} return {pct(base.benchmark_pct)}</p>
    {tests.map((t,i)=><article key={t.inputs.reference} className="stress-result">
      <h4>Scenario {i+1} · DEMOA {pct(t.inputs.demoa)} · DEMOB {pct(t.inputs.demob)}</h4>
      <div className="metrics">
        <article><small>Stressed value</small><strong>{money(t.stressed)}</strong></article>
        <article><small>Change</small><strong>{money(t.pnl)}</strong></article>
        <article><small>Impact</small><strong>{pct(t.pnl_pct)}</strong></article>
        <article><small>Loss limit {pct(t.inputs.loss_limit)}</small><strong className={t.exceeds_loss?"breach":""}>{t.exceeds_loss?"Loss limit exceeded":"Within limit"}</strong></article>
      </div>
      <small>Single holding limit {pct(t.inputs.weight_limit)} · Pre-shock weights including cash in equity</small>
      {!t.positions.length&&<p>Cash only. Price changes have no effect.</p>}
      {t.positions.map(p=><div key={p.symbol} className="row">
        <strong>{p.symbol} × {Number(p.units)}</strong><span>{money(p.value)} · {pct(p.weight_pct)}</span>
        <span>Impact {money(p.impact)}</span><strong className={p.overweight?"breach":""}>{p.overweight?"Weight limit exceeded":"Within limit"}</strong>
      </div>)}
    </article>)}
  </>;
}

export function RiskPanel({api,id,suffix,data}){
  const [runs,setRuns]=useState([]);
  const [rid,setRid]=useState("");
  const [report,setReport]=useState(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [reload,setReload]=useState(0);
  const retry=useRef(null);
  const path="/risk-runs";
  const url=path+"/"+rid+"/stress-tests"+suffix;
  useEffect(()=>{
    let active=true;
    setReport(null);setSaved("");
    const work=rid?Promise.all([api(path+"/"+rid+suffix),api(url)]):api(path+suffix+"&portfolio_id="+id);
    work.then(result=>{
      if(!active)return;
      if(rid)setReport({base:result[0],tests:result[1]});
      else {setRuns(result);setRid(result[0]?.run_id||"");}
    }).catch(e=>{if(active)setError(e.message);});
    return ()=>{active=false;};
  },[api,id,suffix,rid,url,reload]);
  async function submit(e){
    e.preventDefault();
    const compare=e.nativeEvent.submitter?.value==="compare";
    const {end,...fields}=Object.fromEntries(new FormData(e.currentTarget));
    const signature=JSON.stringify([compare?rid:null,end,fields]);
    if(signature!==retry.current?.signature)retry.current={signature,reference:crypto.randomUUID()};
    const scenario={...fields,reference:retry.current.reference};
    setError("");setBusy(true);
    try{
      if(compare)await api(url,"POST",scenario);
      else {
        const {run_id}=await api(path+suffix,"POST",{scenario,end,portfolio_id:id,revision:data.events.length,benchmark:data.benchmark});
        setRuns(old=>[{run_id,end},...old.filter(r=>r.run_id!==run_id)].slice(0,50));
        setRid(run_id);
      }
      retry.current=null;setReload(n=>n+1);
    } catch(e){setError(e.message+" Refresh if the ledger changed.");}
    finally{setBusy(false);}
  }
  const [saved,setSaved]=useState("");
  async function saveReport(e){
    e.preventDefault();
    const title=e.currentTarget.elements.namedItem("title").value;
    setBusy(true);setError("");setSaved("");
    try{
      await api(path+"/"+rid+"/reports"+suffix,"POST",{title,scenario_count:report.tests.length});
      setSaved("Saved to Research · "+title);
    } catch(e){setError(e.message+" Reload to check for changes to this run.");}
    finally{setBusy(false);}
  }
  async function exportTests(){
    setBusy(true);setError("");
    try{download(await api(url+"&format=csv"),"stress-"+rid+".csv");}
    catch(e){setError(e.message);}
    finally{setBusy(false);}
  }
  return <section className="period">
    <h2>Portfolio stress tests</h2>
    <p>Apply hypothetical price changes to a synthetic USD close. Units and cash stay fixed. Limits flag results for review only.</p>
    <form onSubmit={submit}><fieldset disabled={busy}>
      <legend>Custom price shocks and limits</legend>
      <div className="actions">
        <label>New run close<select name="end" defaultValue={data.points.at(-1).day}>{data.points.map(p=><option key={p.day}>{p.day}</option>)}</select></label>
        {[["demoa","DEMOA shock",-20],["demob","DEMOB shock",-10],["loss_limit","Maximum loss",10],["weight_limit","Maximum holding weight",50]].map(([k,label,d])=>
          <label key={k}>{label} (%)<input name={k} type="number" required min={d<0?-100:0} max="100" step=".01" defaultValue={d}/></label>)}
        <button value="new">Save stress run</button>
        {report&&<button value="compare">Compare on saved close {report.base.end}</button>}
      </div>
    </fieldset></form>
    {!!runs.length&&<div className="actions">
      <label>Saved risk runs<select disabled={busy} value={rid} onChange={e=>{setReport(null);setRid(e.target.value);}}>
        {runs.map(r=><option key={r.run_id} value={r.run_id}>{r.end} · {r.run_id.slice(0,8)}</option>)}</select></label>
      <button disabled={!report||busy} onClick={exportTests}>Download stress CSV</button>
    </div>}
    {error&&<p role="alert">{error}</p>}
    {report&&<>
      <form key={rid} className="actions" onSubmit={saveReport}>
        <label>Risk report title<input required name="title" maxLength={300} defaultValue={"Stress review "+report.base.end}/></label>
        <button disabled={busy}>Save risk report</button>
      </form>
      {saved&&<p role="status">{saved}</p>}
      <Results report={report}/>
    </>}
  </section>;
}
