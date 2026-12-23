"use client";
import {useWorkspace, WorkspacePicker} from "./workspace-selection";

import Market from "./market";
import Workflows from "./workflows";
import Screens from "./screens";
import Backtests from "./backtests";
import Research from "./research";
import Documents from "./documents";
import Performance from "./performance";
import {useState,useEffect} from "react";

const money = value => value==null?"Unavailable":Number(value).toLocaleString("en-US",{style:"currency",currency:"USD"});
const date = value => new Date(value).toISOString().slice(0,10);
const colors = ["#146456","#934216","#553bb7"];

function Comparison({result}) {
  if (!result.series.length) return <p role="status">Fewer than two shared dates. Choose other instruments or dates.</p>;
  const all=result.series.flatMap(s => s.values.map(Number));
  const low=Math.min(...all), high=Math.max(...all);
  const y=v=>190-170*(Number(v)-low)/(high-low||1);
  return <>
    <h3>Growth of 100 · Raw closes</h3>
    <small>{date(result.dates[0])} to {date(result.dates.at(-1))} UTC · {result.dates.length} shared dates</small>
    <svg viewBox="0 0 600 215" role="img" aria-label="Normalized performance comparison">
      {[low,100,high].filter((v,i,a)=>a.indexOf(v)===i).map(v=><g key={v}>
        <text x="1" y={y(v)+4} fontSize="12">{v.toFixed(2)}</text>
        <path d={"M50 "+y(v)+"h540"} stroke="#bbc9d0"/>
      </g>)}
      {result.series.map((s,i)=><polyline key={s.symbol} fill="none" stroke={colors[i]} strokeWidth="2.5"
        strokeDasharray={i===1?"7 3":undefined}
        points={s.values.map((v,n)=>(50+540*n/(s.values.length-1))+","+y(v)).join(" ")}/>)}
    </svg>
    {result.series.map((s,i)=><div className="row" key={s.symbol} style={{color:colors[i]}}>
      <strong>{s.symbol} · {i===1?"dashed":"solid"}</strong><span>{Number(s.return_pct).toFixed(2)}% return</span>
    </div>)}
    <small>Demo snapshot {result.snapshot_id}</small>
  </>;
}

function Compare({api,suffix,items}) {
  const [result,setResult]=useState(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  async function submit(e) {
    e.preventDefault();
    const params=new URLSearchParams(new FormData(e.currentTarget));
    for(const k of ["start","end"]) if(!params.get(k)) params.delete(k);
    setResult(null); setError("");
    if(params.getAll("instrument_id").length<2) { setError("Select at least two instruments."); return; }
    setBusy(true);
    try { setResult(await api("/instruments/compare"+suffix+"&"+params)); }
    catch {setError("Check the dates and retry the comparison.");}
    finally {setBusy(false);}
  }
  return <section className="panel"><h2>Compare instruments</h2>
    <form onSubmit={submit} onChange={()=>setResult(null)}>
      <fieldset disabled={busy}><legend>Choose two or more</legend>
        {items.map(item=><label className="choice" key={item.instrument_id}>
          <input type="checkbox" name="instrument_id" value={item.instrument_id}/>
          {item.symbol} · {item.instrument_name}
        </label>)}
        <div className="actions"><label>Start date<input type="date" name="start"/></label>
          <label>End date<input type="date" name="end"/></label></div>
      </fieldset>
      <button disabled={busy}>Compare returns</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {result && <Comparison result={result}/>}
  </section>;
}

function Snapshot({snapshot:s}) {
  return <section className="panel snapshot">
    <h2>{s.name}</h2>
    <small>{s.source} · {date(s.as_of_at)} UTC · USD</small>
    <div className="metrics">
      {[["Total value",s.total_equity_value],["Holdings",s.total_market_value],["Cash",s.cash_value],["Unrealized P&L",s.unrealized_pnl]].map(([key,v])=>
        <article key={key}><small>{key}</small><strong>{money(v)}</strong></article>)}
    </div>
    {s.positions.map(p=><div className="row" key={p.symbol}>
      <div><strong>{p.symbol}</strong><small>{Number(p.quantity)} units at {money(p.market_price)}</small></div>
      <span>Average cost {money(p.average_cost)}</span>
      <span>Value {money(p.market_value)}</span>
      <span>Weight {(Number(p.portfolio_weight)*100).toFixed(2)}%</span>
      <span>Unrealized {money(p.position_pnl)}</span>
    </div>)}
    <small>Weights include cash in the total. Missing average costs leave total P&L unavailable.</small>
    <small>Snapshot {s.data_snapshot_id}</small>
  </section>;
}

function Analysis({api,workspace}) {
  const suffix="?workspace_id="+workspace;
  const [data,setData]=useState(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  useEffect(()=>{
    let active=true;
    Promise.all([api("/instruments"+suffix),api("/portfolios"+suffix)]).then(([items,saved])=>{
      if(active) setData({items,saved});
    }).catch(()=>{if(active)setError("Analysis unavailable. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,suffix]);

  async function save(e) {
    e.preventDefault();
    const form=e.currentTarget;
    const fields=new FormData(form);
    const holdings=[];
    for(const {instrument_id:id} of data.items) {
      const quantity=fields.get("q"+id),cost=fields.get("c"+id);
      if(cost && !quantity) {setError("Enter a quantity for each cost.");return;}
      if(quantity) holdings.push({instrument_id:id,quantity,average_cost:cost||null});
    }
    if(!holdings.length) {setError("Enter at least one holding.");return;}
    setBusy(true);setError("");
    try {
      await api("/portfolios"+suffix,"POST",{name:fields.get("name"),cash:fields.get("cash"),holdings});
      form.reset();
      try {setData({...data,saved:await api("/portfolios"+suffix)});}
      catch {setError("Snapshot saved. Refresh to reload.");}
    } catch (e) { setError(e.message+" Every holding needs a price. DEMOC has no quote."); }
    finally {setBusy(false);}
  }

  if(!data) return <p role="status">{error||"Loading analysis…"}</p>;
  if(!data.items.length) return <p>Load the synthetic market sample to begin.</p>;
  return <>
    <div className="columns">
      <Compare api={api} items={data.items} suffix={suffix}/>
      <section className="panel"><h2>Manual portfolio</h2>
        <small>Save a private, fixed valuation using the latest demo closes. No orders are placed.</small>
        <form onSubmit={save}>
          <label>Portfolio name<input required maxLength={180} name="name"/></label>
          <label>Cash in USD<input required type="number" step="0.01" min="0" name="cash"/></label>
          {data.items.map(({instrument_id:id,symbol})=><div className="actions" key={id}>
            <label>{symbol} quantity<input type="number" min="0.0001" step="0.0001" name={"q"+id}/></label>
            <label>{symbol} average cost<input type="number" min="0" step="0.0001" name={"c"+id} placeholder="Optional"/></label>
          </div>)}
          <button disabled={busy}>Save valuation</button>
        </form>
        {error && <p role="alert">{error}</p>}
      </section>
    </div>
    {data.saved.map(s=><Snapshot snapshot={s} key={s.portfolio_snapshot_id}/>)}
  </>;
}

export default function Analytics({api,selection,market=false,workflows=false,screens=false,backtests=false,history=false,documents=false,research=false}) {
  const {spaces, failed, id} = useWorkspace({api, ...selection});
  if(failed) return <p role="alert">Cannot load workspaces. Refresh to retry.</p>;
  if(!spaces) return <p>Loading workspaces…</p>;
  if(!spaces.length) return <p>Create or join a workspace to begin analysis.</p>;
  return <div className="analytics">
    {!documents&&!research&&<p className="subtle">Synthetic data only · Daily prices · No live balances</p>}
    <WorkspacePicker label={research?"Research workspace":documents?"Document workspace":"Analysis workspace"} spaces={spaces} id={id} choose={selection.choose}/>
    {id && (market?<Market api={api} workspace={id} key={id}/>:workflows?<Workflows api={api} workspace={id} key={id}/>:screens?<Screens api={api} workspace={id} key={id}/>:backtests?<Backtests api={api} workspace={id} key={id}/>:research?<Research api={api} workspace={id} key={id}/>:documents?<Documents api={api} workspace={id} key={id}/>:history?<Performance api={api} workspace={id} key={id}/>:<Analysis api={api} workspace={id} key={id}/>)}
  </div>;
}
