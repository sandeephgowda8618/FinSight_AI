"use client";

import StrategyLibrary from "./strategy-library";
import {useState,useEffect,useRef} from "react";

const usd=n=>Number(n).toLocaleString("en-US",{style:"currency",currency:"USD"});
const pct=n=>Number(n).toFixed(2)+"%";

function Result({run}) {
  const {settings:s,points,trades}=run;
  const values=points.flatMap(p=>[Number(p.equity),Number(p.benchmark)]);
  const low=Math.min(...values),high=Math.max(...values);
  const line=key=>points.map((p,i)=>[10+580*i/(points.length-1),174-160*(Number(p[key])-low)/(high-low||1)].join(",")).join(" ");
  return <section className="panel">
    <h2>Simulated performance</h2>
    <p>{s.symbol} · {s.window}-day average · {s.start} to {s.end}</p>
    <small>{usd(s.capital)} initial · {s.fee_bps} bps fees + {s.slippage_bps} bps slippage per fill</small>
    {s.allocation_pct&&<p>Entry budget {s.allocation_pct}% · Stop {s.stop_pct?s.stop_pct+"%":"off"} · Holding limit {s.max_days?s.max_days+" closes":"off"}</p>}
    <div className="metrics">
      <div>Net return<strong>{pct(run.return_pct)}</strong></div>
      <div>{s.benchmark} benchmark<strong>{pct(run.benchmark_pct)}</strong></div>
      <div>Max drawdown<strong>{pct(run.drawdown_pct)}</strong></div>
      <div>Total costs<strong>{usd(run.costs)}</strong></div>
    </div>
    <h3>Account value · {usd(points.at(-1).equity)} at close</h3>
    <small>Solid green strategy · Dashed brown buy and hold · {usd(low)} to {usd(high)}</small>
    <svg viewBox="0 0 600 188" role="img" aria-label="Strategy and benchmark equity curves">
      <polyline fill="none" stroke="#146456" strokeWidth="3" points={line("equity")}/>
      <polyline fill="none" stroke="#934216" strokeWidth="2" strokeDasharray="7 4" points={line("benchmark")}/>
    </svg>
    <div className="row"><small>{s.start}</small><small>{s.end}</small></div>
    <details><summary>{trades.length} simulated fills · {run.open_units} shares still held</summary>
      {trades.map(t=><p key={t.day}>{t.signal_date} signal {t.reason} → {t.day} {t.side} {t.quantity} at {usd(t.price)} · cost {usd(t.cost)}</p>)}
    </details>
    <details><summary>Daily values and drawdown</summary>
      {points.map(p=><p key={p.day}>{p.day} · {usd(p.equity)} vs {usd(p.benchmark)} · {pct(p.drawdown_pct)} drawdown {p.cash!=null&&" · "+usd(p.cash)+" cash · "+p.units+" shares · "+(p.target||"warming up")}</p>)}
    </details>
    <small>Snapshot {run.snapshot_id} · Strategy version {run.strategy_version_id}</small>
  </section>;
}

export default function Backtests({api,workspace}) {
  const suffix="?workspace_id="+workspace, base="/backtest-runs";
  const [dates,setDates]=useState(null),[runs,setRuns]=useState([]),[run,setRun]=useState(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const [validate,setValidate]=useState(false);
  const reference=useRef(null);
  useEffect(()=>{
    let active=true;
    async function load(){
      const [rows,items]=await Promise.all([api(base+suffix),api("/instruments"+suffix+"&q=DEMOA")]);
      const bars=items.length?await api("/instruments/"+items[0].instrument_id+"/bars"+suffix):[];
      const latest=rows.length?await api(base+"/"+rows[0].run_id+suffix):null;
      if(active){setRuns(rows);setRun(latest);setDates(bars.map(b=>new Date(b.bar_time).toISOString().slice(0,10)).sort());}
    }
    load().catch(()=>{if(active)setError("Unable to load simulations. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,suffix]);
  async function open(id,body){
    setBusy(true);setError("");
    try {
      if(body){
        const saved=await api(base+suffix,"POST",body);
        id=saved.run_id;
        setRuns(await api(base+suffix));
      }
      setRun(await api(base+"/"+id+suffix));
      reference.current=null;return true;
    }catch{setError("Unable to open this run. Check the dates, available history and permissions.");}
    finally{setBusy(false);}
  }
  function submit(e){
    e.preventDefault();
    const body=Object.fromEntries(new FormData(e.currentTarget));
    if(dates.indexOf(body.end)-dates.indexOf(body.start)<Number(body.window)){
      setError("Allow a full moving average window plus at least one trading day.");return;
    }
    if(validate){
      const alternatives=body.alternatives.split(",").map(x=>Number(x.trim()));
      const windows=[Number(body.window),...alternatives];
      const split=dates.indexOf(body.holdout);
      if(alternatives.length>5||new Set(windows).size!==windows.length||windows.some(n=>!Number.isInteger(n)||n<2||n>60)){
        setError("Enter one to five different whole numbers from 2 to 60, excluding the base window.");return;
      }
      if(Math.min(split-dates.indexOf(body.start),Math.floor((dates.indexOf(body.end)-split+1)/Number(body.folds)))<=Math.max(...windows)){
        setError("Each period needs more observations than the longest window.");return;
      }
      body.validation={holdout_start:body.holdout,alternatives,folds:Number(body.folds)};delete body.folds;
      delete body.holdout;delete body.alternatives;
    }
    reference.current??=crypto.randomUUID();
    open(null,{...body,reference:reference.current});
  }
  if(!dates)return <p role="status">{error||"Loading simulations…"}</p>;
  return <>
    {error&&<p role="alert">{error}</p>}
    <div className="columns"><section className="panel">
      <h2>Moving average strategy</h2>
      <p>Buy whole shares when the close is above its trailing average. Sell at or below it. Signals execute at the next close. No orders are placed.</p>
      {dates.length?<form onSubmit={submit} onChange={()=>{reference.current=null;setError("");}}>
        <fieldset disabled={busy}><legend>Daily simulation</legend>
          <div className="actions">
            <label>Instrument<select name="symbol"><option>DEMOA</option><option>DEMOB</option></select></label>
            <label>Benchmark<select name="benchmark"><option>DEMOB</option><option>DEMOA</option></select></label>
          </div>
          <div className="actions">{["start","end"].map(k=><label key={k}>Period {k}<select name={k} defaultValue={k==="start"?dates[0]:dates.at(-1)}>{dates.map(d=><option key={d}>{d}</option>)}</select></label>)}</div>
          <div className="actions">
            <label>Capital in USD<input required type="number" name="capital" step=".01" min=".01" defaultValue="10000"/></label>
            <label>Average days<input required type="number" name="window" min="2" max="60" defaultValue="10"/></label>
          </div>
          <div className="actions">
            <label>Fees (bps)<input required type="number" min="0" max="500" name="fee_bps" defaultValue="5"/></label>
            <label>Slippage (bps)<input required type="number" min="0" max="500" name="slippage_bps" defaultValue="5"/></label>
          </div>
          <div className="actions">
            <label>Entry budget (%)<input name="allocation_pct" required type="number" min="1" max="100" defaultValue="100"/></label>
            <label>Stop loss (%)<input name="stop_pct" required type="number" min="0" max="100" defaultValue="0"/></label>
            <label>Maximum closes held<input name="max_days" required type="number" min="0" max="90" defaultValue="0"/></label>
          </div>
          <small>Zero disables a stop or holding limit. Exits fill at the next close and may exceed a loss threshold.</small>
          <label className="choice"><input type="checkbox" checked={validate} onChange={e=>setValidate(e.target.checked)}/>Test alternative windows</label>
          {validate&&<>
            <label>Other windows in days<input required name="alternatives" defaultValue="5, 15" maxLength={40}/></label>
            <label>Walk-forward folds<input required type="number" min="1" max="5" name="folds" defaultValue="1"/></label>
            <label>Holdout start<select name="holdout" defaultValue={dates[Math.floor(dates.length*2/3)]}>{dates.map(d=><option key={d}>{d}</option>)}</select></label>
            <small>Rank by training return before each fold. Each fold needs more days than the longest average and restarts in cash. The full-period chart always shows the base window.</small>
          </>}
          <button>Run simulation</button>
        </fieldset>
      </form>:<p>Load the demo snapshot to simulate.</p>}
      <small>100 bps = 1%. Benchmark assumes fractional shares and no costs. Open positions are marked at the final close. No dividends or taxes.</small>
    </section>
    <section className="panel"><h2>Saved simulations</h2>
      {runs.length?<label>Private runs · latest 50<select disabled={busy} value={run?.run_id||""} onChange={e=>open(e.target.value)}>
        {runs.map(({run_id,settings:s})=><option key={run_id} value={run_id}>{s.symbol} · {s.window} days · {s.end} · {run_id.slice(0,8)}</option>)}
      </select></label>:<p>Run a simulation to save the results here.</p>}
      {run&&<>
        <Result run={run}/>
        {run.validation&&<ValidationResult key={run.run_id} run={run}/>}
        <RunTools key={run.run_id} api={api} base={base} suffix={suffix} runs={runs} run={run}/>
      </>}
    </section></div>
    <StrategyLibrary api={api} suffix={suffix} run={run} open={open} busy={busy}/>
  </>;
}

function ValidationResult({run}) {
  const [index,setIndex]=useState(0);
  const folds=run.validation.folds||[run.validation];
  const v=folds[index];
  const start=v.start||run.settings.validation.holdout_start;
  return <section className="panel">
    <h2>Out-of-sample validation</h2>
    {folds.length>1&&<>
      <h3>Walk-forward results</h3>
      {folds.map((f,i)=><div key={f.start} className="row">
        <button aria-pressed={index===i} onClick={()=>setIndex(i)}>Inspect fold {i+1}</button>
        <span>{f.start} to {f.end} · {f.selected_window} days</span><strong>{pct(f.holdout.return_pct)} net</strong>
      </div>)}
    </>}
    <p>Training · {run.settings.start} to {v.training_end}</p>
    {v.candidates.map(c=><div className="row" key={c.window}>
      <strong>{c.window} days {v.selected_window===c.window?"· selected":""}</strong>
      <span>{pct(c.return_pct)} net · {pct(c.drawdown_pct)} drawdown · {c.fills} fills</span>
    </div>)}
    <small>{v.selection}. Repeated tuning against the same holdout can bias results.</small>
    <h3>Holdout · {start} to {v.end||run.settings.end}</h3>
    <p>{v.selected_window}-day average · {pct(v.holdout.return_pct)} net vs {pct(v.holdout.benchmark_pct)} benchmark</p>
    <small>{pct(v.holdout.drawdown_pct)} maximum drawdown · {usd(v.holdout.costs)} costs · {v.holdout.trades.length} fills. Cash and moving average reset at the split.</small>
  </section>;
}

function Overlay({comparison}) {
  const series=comparison.runs.map(r=>r.points.map(p=>100*Number(p.equity)/Number(r.settings.capital)));
  const low=Math.min(...series.flat()), high=Math.max(...series.flat());
  return <section className="panel">
    <h2>Run comparison</h2>
    <p>Full-period net return difference (A − B) · {Number(comparison.difference_pp).toFixed(2)} percentage points</p>
    <small>Growth of 100 · {low.toFixed(2)} to {high.toFixed(2)}</small>
    <svg viewBox="0 0 600 188" role="img" aria-label="Normalized saved run comparison">
      {series.map((values,i)=><polyline key={i} fill="none" stroke={i?"#934216":"#146456"} strokeWidth="3" strokeDasharray={i?"7 4":undefined}
        points={values.map((v,j)=>[10+580*j/(values.length-1),174-160*(v-low)/(high-low||1)].join(",")).join(" ")}/>)}
    </svg>
    {comparison.runs.map(({settings:s,...r},i)=><div key={r.run_id}>
      <h3>{i?"B · dashed":"A · solid"} · {s.symbol} · {s.window} days</h3>
      <p>{pct(r.return_pct)} net · {pct(r.drawdown_pct)} drawdown · {usd(r.costs)} costs</p>
      <small>{usd(s.capital)} · {s.benchmark} benchmark · {s.fee_bps} bps fees + {s.slippage_bps} bps slippage · Strategy {r.strategy_version_id}</small>
    </div>)}
  </section>;
}

function RunTools({api,run,runs,suffix,base}) {
  const options=runs.filter(r=>r.run_id!==run.run_id&&r.settings.start===run.settings.start&&r.settings.end===run.settings.end);
  const [comparison,setComparison]=useState(null);
  const [error,setError]=useState("");
  const [pending,setPending]=useState(false);
  async function execute(id) {
    setError("");setPending(true);
    try {
      if(id){
        setComparison(await api(base+"/compare"+suffix,"POST",{run_ids:[run.run_id,id]}));
      } else {
        const blob=await api(base+"/"+run.run_id+"/exports"+suffix,"POST");
        const link=document.createElement("a");
        link.href=URL.createObjectURL(blob);
        link.download="backtest-"+run.run_id+".json";
        link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),1000);
      }
    }catch{setError(id?"Cannot compare these runs. Check the data snapshot and access.":"Download failed. Try again.");}
    finally{setPending(false);}
  }
  return <>
    <button disabled={pending} onClick={()=>execute()}>Download run JSON</button>
    {options.length?<form onSubmit={e=>{e.preventDefault();execute(e.currentTarget.elements.other.value);}}>
      <label>Compare with<select name="other" disabled={pending} onChange={()=>setComparison(null)}>
        {options.map(({run_id,settings:s})=><option key={run_id} value={run_id}>{s.symbol} · {s.window} days · {run_id.slice(0,8)}</option>)}
      </select></label>
      <button disabled={pending}>Compare runs</button>
    </form>:<p>Save another run with the same dates to compare.</p>}
    {error&&<p role="alert">{error}</p>}
    {comparison&&<Overlay comparison={comparison}/>}
  </>;
}
