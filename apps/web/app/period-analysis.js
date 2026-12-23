"use client";

import {useEffect, useState} from "react";

const dollars = value => Number(value).toLocaleString("en-US",{style:"currency",currency:"USD"});
const percent = value => value==null?"Unavailable":value.toFixed(2)+"%";

function Correlations({matrix}) {
  const symbols=Object.keys(matrix);
  if(symbols.length<2) return <p>Choose another benchmark or include a second holding to compare returns.</p>;
  return <>
    <table className="correlations">
      <caption>Daily returns · paired observations</caption>
      <thead><tr><th scope="col">Symbol</th>{symbols.map(s=><th scope="col" key={s}>{s}</th>)}</tr></thead>
      <tbody>{symbols.map(a=><tr key={a}><th scope="row">{a}</th>
        {symbols.map(b=>{
          const {value,n}=matrix[a][b];
          const color=value==null?"#edf1f4":value<0?"rgba(211,101,55,"+(-value*.4)+")":"rgba(43,168,145,"+(value*.4)+")";
          return <td key={b} style={{backgroundColor:color}}>
            <strong>{value==null?"—":value.toFixed(3)}</strong><small>n = {n}</small>
          </td>;
        })}
      </tr>)}</tbody>
    </table>
    <small>Teal indicates positive correlation and orange indicates negative. A dash means too few pairs or no variation.</small>
  </>;
}

function Breakdown({report:r}) {
  const max=Math.max(0,...r.contributions.map(c=>Math.abs(Number(c.pnl))));
  return <>
    <small>Synthetic USD · {r.start} through {r.end} UTC · {r.observations} daily returns</small>
    <div className="metrics">
      <article><small>Net gain or loss</small><strong>{dollars(r.net)}</strong></article>
      <article><small>Period return</small><strong>{percent(r.series.at(-1).total_pct)}</strong></article>
      <article><small>One-day VaR · 95%</small><strong>{percent(r.var_pct)}</strong></article>
      <article><small>Expected shortfall · 95%</small><strong>{percent(r.es_pct)}</strong></article>
    </div>
    <small>{r.observations<20?"Loss estimates need at least 20 daily returns.":"Historical losses shown as positive percentages. Negative values indicate gains. Short samples are illustrative."}</small>
    <div className="columns">
      <div>
        <h3>Contribution by holding</h3>
        {!r.contributions.length && <p>No positions held across closes.</p>}
        {r.contributions.map(c=><div key={c.symbol} className="breakdown">
          <div className="row"><strong>{c.symbol}</strong><span>{dollars(c.pnl)}</span></div>
          <div className="track" aria-hidden="true">
            <div style={{width:(max?Math.abs(Number(c.pnl))/max*100:0)+"%",background:Number(c.pnl)<0?"#ae462b":"#127465"}}/>
          </div>
        </div>)}
        <small>Dividends {dollars(r.dividends)} · Fees {dollars(r.fees)} · Net external flow {dollars(r.external_flow)}</small>
      </div>
      <div>
        <h3>Closing allocation</h3>
        {r.allocation.map(a=><div key={a.symbol} className="breakdown">
          <div className="row"><strong>{a.symbol}</strong><span>{dollars(a.value)} · {percent(a.weight_pct)}</span></div>
          <div className="track" aria-hidden="true"><div style={{width:a.weight_pct+"%"}}/></div>
        </div>)}
        <small>FSDEMO equities {dollars(r.equities)} · USD cash {dollars(r.cash)} · Sector data unavailable</small>
      </div>
    </div>
    <h3>Correlation heatmap</h3>
    <Correlations matrix={r.matrix}/>
  </>;
}

export default function PeriodAnalysis({api,base,suffix,data}) {
  const dates=data.points.map(p=>p.day);
  const [start,setStart]=useState(dates[0]);
  const [end,setEnd]=useState(dates.at(-1));
  const [report,setReport]=useState(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const query=suffix+"&"+new URLSearchParams({start,end,benchmark:data.benchmark});
  useEffect(()=>{
    let active=true;
    setReport(null);setError("");
    api(base+"/attribution"+query).then(r=>{
      if(!active)return;
      if(r.revision!==data.events.length) setError("History changed. Refresh before reviewing this period.");
      else setReport(r);
    }).catch(()=>{if(active)setError("Period analysis unavailable. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,base,query,data]);

  async function download(){
    setBusy(true);setError("");
    try {
      const csv=await api(base+"/analytics-export"+query+"&revision="+report.revision,"POST");
      const url=URL.createObjectURL(csv);
      const link=document.createElement("a");
      link.href=url;
      link.download="portfolio-"+start+"-"+end+".csv";
      link.click();
      setTimeout(()=>URL.revokeObjectURL(url),10000);
    } catch {setError("Export unavailable. Refresh the history and check your permissions.");}
    finally {setBusy(false);}
  }

  return <section className="period">
    <h2>Period analysis</h2>
    <div className="actions">
      <label>Period start<select value={start} disabled={busy} onChange={e=>setStart(e.target.value)}>
        {dates.map(d=><option key={d} disabled={d>end}>{d}</option>)}
      </select></label>
      <label>Period end<select value={end} disabled={busy} onChange={e=>setEnd(e.target.value)}>
        {dates.map(d=><option key={d} disabled={d<start}>{d}</option>)}
      </select></label>
      <button disabled={!report||busy} onClick={download}>Download analysis CSV</button>
    </div>
    {error&&<p role="alert">{error}</p>}
    {report?<Breakdown report={report}/>:!error&&<p role="status">Calculating period…</p>}
  </section>;
}
