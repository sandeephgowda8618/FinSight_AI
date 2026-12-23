"use client";

import PeriodAnalysis from "./period-analysis";
import {ActivityImport,RiskPanel} from "./portfolio-tools";
import {useState,useEffect,useRef} from "react";

const format = (n,unit="") => n == null ? "Unavailable" : Number(n).toFixed(2)+unit;
const pct = n => format(n,"%");
const usd = n => Number(n).toLocaleString("en-US",{style:"currency",currency:"USD"});

function Plot({points,benchmark,drawdown=false}) {
  const keys=drawdown?["drawdown_pct"]:["total_pct","benchmark_pct"];
  const values=points.flatMap(p=>keys.map(k=>p[k]));
  const hi=Math.max(0,...values),lo=Math.min(0,...values);
  const y=n=>176-150*(n-lo)/(hi-lo||1);
  const x=i=>76+545*i/Math.max(1,points.length-1);
  const title=drawdown?"Drawdown from peak":"Cumulative return";
  return <div>
    <h3>{title}</h3>
    <small>{drawdown?"Portfolio · percentage below previous peak":"Solid · Portfolio   /   Dashed · "+benchmark}</small>
    <svg viewBox="0 0 640 215" role="img" aria-label={title}>
      {[lo,0,hi].filter((n,i,a)=>a.indexOf(n)===i).map(n=><g key={n}>
        <text x="0" y={y(n)+5} fontSize="14">{pct(n)}</text>
        <path d={"M76 "+y(n)+"h545"} stroke="#c6d5db"/>
      </g>)}
      {keys.map((k,i)=><polyline key={k} fill="none" strokeWidth="3"
        stroke={drawdown?"#a23b32":i?"#6547a6":"#126557"} strokeDasharray={i?"7 4":undefined}
        points={points.map((p,n)=>x(n)+","+y(p[k])).join(" ")}/>)}
      <text x="76" y="205" fontSize="14">{points[0].day}</text>
      <text x="620" y="205" fontSize="14" textAnchor="end">{points.at(-1).day}</text>
    </svg>
  </div>;
}

function Report({data}) {
  const [day,setDay]=useState("");
  const p=data.points.find(row=>row.day===day)||data.points.at(-1);
  return <>
    <div className="metrics">
      {[["Closing value",usd(data.points.at(-1).equity)],["Annualized volatility",pct(data.volatility_pct)],
        ["Maximum drawdown",pct(data.max_drawdown_pct)],["Sharpe ratio",format(data.sharpe)],["Beta",format(data.beta)]].map(([k,v])=>
          <article key={k}><small>{k}</small><strong>{v}</strong></article>)}
    </div>
    <small>{data.observations} daily returns · 252 periods per year · 0% assumed risk-free rate. Short samples are illustrative only.</small>
    {data.observations>0?<div className="columns">
      <Plot points={data.points} benchmark={data.benchmark}/><Plot points={data.points} drawdown/>
    </div>:<p>Only the opening observation is available.</p>}
    <label>Inspect closing date<select value={p.day} onChange={e=>setDay(e.target.value)}>
      {data.points.map(row=><option key={row.day}>{row.day}</option>)}
    </select></label>
    <div className="row"><span>Value {usd(p.equity)}</span><span>Cash {usd(p.cash)}</span><span>External flow {usd(p.flow)}</span></div>
    <div className="row"><span>Daily {pct(p.daily_pct)}</span><span>Cumulative {pct(p.total_pct)}</span>
      <span>{data.benchmark} {pct(p.benchmark_pct)}</span><span>Drawdown {pct(p.drawdown_pct)}</span></div>
    <div className="row"><span>Realized {usd(p.realized_pnl)}</span><span>Unrealized {usd(p.unrealized_pnl)}</span>
      <span>Dividends {usd(p.dividends)}</span><span>Fees {usd(p.fees)}</span></div>
    <small>Weighted average cost · Dividends and fees shown separately</small>
    <small>Final holdings · {Object.entries(data.holdings).map(([k,v])=>k+" × "+Number(v)).join(", ")||"Cash only"}</small>
    <h3>Recorded transactions</h3>
    {data.events.map(e=><div key={e.reference} className="row">
      <span>{e.day}</span><strong>{e.kind} {e.symbol}</strong>
      {e.symbol && <span>{Number(e.quantity)} units at {usd(e.unit_price)}</span>}
      <span>{usd(e.amount)}</span>
    </div>)}
    <small>UTC · USD · Synthetic snapshot {data.snapshot_id}</small>
  </>;
}

function Portfolio({id,api,suffix}) {
  const [benchmark,setBenchmark]=useState("DEMOA");
  const [data,setData]=useState(null);
  const [kind,setKind]=useState("buy");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [revision,setRevision]=useState(0);
  const ref=useRef(null);
  const base="/portfolios/"+id;
  const holding=["buy","sell"].includes(kind);
  useEffect(()=>{
    let active=true;
    setData(null);setError("");
    api(base+"/performance"+suffix+"&benchmark="+benchmark).then(result=>{if(active)setData(result);})
      .catch(()=>{if(active)setError("Could not load history. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,base,suffix,benchmark,revision]);

  async function record(e) {
    e.preventDefault();
    const fields=Object.fromEntries(new FormData(e.currentTarget));
    const signature=JSON.stringify(fields);
    if(ref.current?.signature!==signature) ref.current={signature,key:crypto.randomUUID()};
    setBusy(true);setError("");
    try {
      await api(base+"/transactions"+suffix,"POST",{...fields,reference:ref.current.key});
      ref.current=null;
      setRevision(n=>n+1);
    } catch {
      setError("Record not confirmed. Check dates, cash and available units. Retry unchanged to reuse the same reference.");
    } finally {setBusy(false);}
  }

  return <section className="panel">
    <label>Benchmark<select value={benchmark} disabled={busy} onChange={e=>setBenchmark(e.target.value)}>
      <option>DEMOA</option><option>DEMOB</option>
    </select></label>
    {error && <p role="alert">{error}</p>}
    {!data&&!error&&<p role="status">Loading history…</p>}
    {data&&<>
      <form onSubmit={record}>
        <fieldset disabled={busy}>
          <legend>Record historical activity</legend>
          <small>Append in date order. Purchases and sales use the synthetic close. No orders are submitted.</small>
          <div className="actions">
            <label>Record date<select name="day">
              {data.points.filter(p=>p.day>=data.events.at(-1).day).map(p=><option key={p.day}>{p.day}</option>)}
            </select></label>
            <label>Activity type<select name="kind" value={kind} onChange={e=>setKind(e.target.value)}>
              {["buy","sell","deposit","withdrawal","dividend","fee"].map(k=><option key={k}>{k}</option>)}
            </select></label>
            {holding?<>
              <label>Holding symbol<select name="symbol"><option>DEMOA</option><option>DEMOB</option></select></label>
              <label>Units<input name="quantity" type="number" min="0.0001" step="0.0001" required/></label>
            </>:<label>Amount in USD<input name="amount" type="number" min="0.01" step="0.01" required/></label>}
            <button>Record activity</button>
          </div>
        </fieldset>
      </form>
      <ActivityImport api={api} path={base+"/transactions/import"+suffix} day={data.events.at(-1).day} busy={busy} setBusy={setBusy} refresh={()=>setRevision(n=>n+1)}/>
      <Report data={data}/>
      <PeriodAnalysis api={api} base={base} suffix={suffix} data={data}/>
      <RiskPanel api={api} id={id} suffix={suffix} data={data}/>
    </>}
  </section>;
}

export default function Performance({api,workspace}) {
  const suffix="?workspace_id="+workspace;
  const [list,setList]=useState(null);
  const [dates,setDates]=useState([]);
  const [id,setId]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    let active=true;
    async function load(){
      const [rows,items]=await Promise.all([api("/portfolios"+suffix+"&history=true"),api("/instruments"+suffix+"&q=DEMOA")]);
      const bars=items.length?await api("/instruments/"+items[0].instrument_id+"/bars"+suffix):[];
      if(active){setList(rows);setId(rows[0]?.portfolio_id||"");setDates(bars.map(b=>new Date(b.bar_time).toISOString().slice(0,10)));}
    }
    load().catch(()=>{if(active)setError("History unavailable. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,suffix]);

  async function create(e) {
    e.preventDefault();
    const form=e.currentTarget;
    const body=Object.fromEntries(new FormData(form));
    setBusy(true);setError("");
    try {
      const result=await api("/portfolios"+suffix,"POST",body);
      setList([{...result,name:body.name},...list]);setId(result.portfolio_id);form.reset();
    } catch(e){setError(e.message);}
    finally {setBusy(false);}
  }

  if(!list)return <p role="status">{error||"Loading portfolios…"}</p>;
  if(!dates.length)return <p>Load the synthetic market sample to record portfolio history.</p>;
  return <>
    <section className="panel">
      <h2>Portfolio history</h2>
      <small>Start with cash at a historical close. These records are separate from single-date valuations. Cash flows are recorded at day end.</small>
      <form className="actions" onSubmit={create}>
        <label>History name<input required name="name" maxLength={180}/></label>
        <label>Opening date<select name="opening_date">{dates.map(d=><option key={d}>{d}</option>)}</select></label>
        <label>Opening cash in USD<input type="number" required min="0.01" step="0.01" name="opening_cash"/></label>
        <button disabled={busy}>Start history</button>
      </form>
      {error&&<p role="alert">{error}</p>}
      {list.length>0&&<label>Saved histories<select value={id} onChange={e=>setId(e.target.value)}>
        {list.map(p=><option key={p.portfolio_id} value={p.portfolio_id}>{p.name}</option>)}
      </select></label>}
    </section>
    {id&&<Portfolio key={id} id={id} api={api} suffix={suffix}/>}
  </>;
}
