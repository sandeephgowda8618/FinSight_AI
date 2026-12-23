"use client";

import {useEffect, useState} from "react";

const day = bar => new Date(bar.bar_time).toISOString().slice(0,10);
const price = value => Number(value).toFixed(2);

const indicators = {none:[],sma:["sma"],ema:["ema"],bands:["upper","sma","lower"],rsi:["rsi"],macd:["macd","signal"],volume:["volume_sma"]};
const colors = ["#8a3b12","#6446aa","#1765a8"];

function Chart({bars, symbol, indicator, setIndicator, candle, setCandle}) {
  const keys = indicators[indicator];
  const separate = ["rsi","macd","volume"].includes(indicator);
  const values = bars.flatMap(b => keys.map(k => b.indicators[k])).filter(v => v!=null).map(Number);
  const overlay = separate ? [] : values;
  const bottom = indicator==="rsi"?0:Math.min(...values);
  const top = indicator==="rsi"?100:Math.max(...values);
  const [index,setIndex] = useState(bars.length-1);
  const selected = bars[index];
  const low = Math.min(...overlay,...bars.map(b => Number(b.low_price)));
  const high = Math.max(...overlay,...bars.map(b => Number(b.high_price)));
  const x = i => (i+.5)*540/bars.length+50;
  const y = p => 180-160*(Number(p)-low)/(high-low||1);
  const width = Math.min(28,270/bars.length);
  const lines = scale => keys.map((key,n) => <polyline key={key} fill="none" stroke={colors[n]} strokeWidth="2"
    points={bars.map((b,i) => b.indicators[key]==null ? "" : x(i)+","+scale(Number(b.indicators[key]))).join(" ")}/>);
  return <>
    <div className="actions">
      <label>Indicator<select value={indicator} onChange={e => setIndicator(e.target.value)}>
        {Object.keys(indicators).map(k => <option key={k} value={k}>{k==="bands"?"Bollinger bands":k==="volume"?"Volume SMA":k==="macd"?"MACD (12, 26, 9)":k.toUpperCase()}</option>)}
      </select></label>
      <button aria-pressed={!candle} onClick={() => setCandle(false)}>Line</button>
      <button aria-pressed={candle} onClick={() => setCandle(true)}>Candlesticks</button>
    </div>
    <svg viewBox="0 0 620 220" role="img" aria-label={symbol+" daily "+(candle?"candlestick":"close")+" chart in "+selected.currency_code}>
      {[low,(low+high)/2,high].map((value,i) => <g key={i}>
        <text x="0" y={y(value)+4} fontSize="13">{price(value)}</text>
        <path d={"M50 "+y(value)+"h540"} stroke="#ccdbe0"/>
      </g>)}
      {!candle && <polyline stroke="#10695e" strokeWidth="3" fill="none"
        points={bars.map((b,i) => x(i)+","+y(b.close_price)).join(" ")}/>}
      {!separate && lines(y)}
      <path d={"M"+x(index)+" 10v180"} stroke="#526675" strokeDasharray="4 3"/>
      {bars.map((b,i) => {
        const open=y(b.open_price), close=y(b.close_price);
        const color=close<=open?"#10695e":"#ae3e27";
        return <g key={b.bar_time} onMouseEnter={() => setIndex(i)} onClick={() => setIndex(i)}>
          <rect x={x(i)-270/bars.length} y="10" width={540/bars.length} height="180" fill={index===i?"#10695e10":"transparent"}/>
          {candle ? <>
            <line x1={x(i)} x2={x(i)} y1={y(b.high_price)} y2={y(b.low_price)} stroke={color} strokeWidth="2"/>
            <rect x={x(i)-width/2} y={Math.min(open,close)} width={width} height={Math.max(2,Math.abs(open-close))} fill={color}/>
          </> : <circle cx={x(i)} cy={close} r="5" fill="#10695e"/>}
          {(i===0 || i===bars.length-1) && <text x={x(i)} y="208" textAnchor={bars.length===1?"middle":i?"end":"start"} fontSize="14">{day(b)}</text>}
        </g>;
      })}
    </svg>
    {separate && values.length>0 && <svg viewBox="0 0 620 100" role="img" aria-label={indicator+" indicator"}>
      <text x="0" y="15" fontSize="12">{price(top)}</text>
      <text x="0" y="90" fontSize="12">{price(bottom)}</text>
      {lines(v => 90-80*(v-bottom)/(top-bottom||1))}
      <path d={"M"+x(index)+" 10v80"} stroke="#526675" strokeDasharray="4 3"/>
    </svg>}
    <div className="actions">{keys.map((k,n) => <strong key={k} style={{color:colors[n]}}>
      {k.toUpperCase()} {selected.indicators[k]==null?"Unavailable":price(selected.indicators[k])}
    </strong>)}</div>
    <label>Observation date<select value={index} onChange={e => setIndex(Number(e.target.value))}>
      {bars.map((b,i) => <option key={b.bar_time} value={i}>{day(b)}</option>)}
    </select></label>
    <p aria-live="polite">Open {price(selected.open_price)} · High {price(selected.high_price)} · Low {price(selected.low_price)} · Close {price(selected.close_price)} · Volume {selected.volume==null?"Unavailable":Number(selected.volume).toLocaleString("en-US")}</p>
    <small>{selected.source} · {selected.freshness_status} · {selected.currency_code} · Snapshot {selected.data_snapshot_id}</small>
  </>;
}

export default function PriceHistory({api,workspace,item}) {
  const [indicator,setIndicator] = useState("sma");
  const [candle,setCandle] = useState(false);
  const [range,setRange] = useState("");
  const [bars,setBars] = useState(null);
  const [error,setError] = useState(false);
  const [downloading,setDownloading]=useState(false);
  const [exportError,setExportError]=useState("");
  const base="/instruments/"+item.instrument_id+"/bars?workspace_id="+workspace;
  const pin=item.data_snapshot_id?"&snapshot_id="+item.data_snapshot_id:"";
  async function download(){
    setDownloading(true);setExportError("");
    try{
      const file=await api(base+range+"&snapshot_id="+bars[0].data_snapshot_id+"&format=csv");
      const link=document.createElement("a");
      link.href=URL.createObjectURL(file);
      link.download=item.symbol+"-"+day(bars[0])+"-"+day(bars.at(-1))+".csv";
      link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    }catch{setExportError("Unable to export. Refresh and verify access.");}
    finally{setDownloading(false);}
  }
  useEffect(() => {
    let active = true;
    setBars(null);setExportError("");
    setError(false);
    api(base+pin+range)
      .then(rows => { if (active) setBars(rows); })
      .catch(() => { if (active) setError(true); });
    return () => { active=false; };
  },[api,base,pin,range]);
  return <section className="inset history">
    <h3>{item.symbol} · Daily prices · UTC</h3>
    <form className="actions" onSubmit={e => {
      e.preventDefault();
      const params = new URLSearchParams();
      for (const [k,v] of new FormData(e.currentTarget)) if (v) params.set(k,v);
      setRange("&"+params.toString());
    }} onReset={() => setRange("")}>
      <label>From<input type="date" name="start"/></label>
      <label>Through<input type="date" name="end"/></label>
      <label>Indicator period<input name="period" type="number" min="2" max="90" defaultValue="20" required/></label>
      <button>Apply dates</button><button type="reset">All dates</button>
    </form>
    {error ? <p role="alert">Unable to load prices. Check the dates or refresh.</p> :
      !bars ? <p>Loading daily prices…</p> : !bars.length ? <p>No prices in this range.</p> :
      <><div className="row"><small>{bars.length} observations · {day(bars[0])} to {day(bars.at(-1))} · Raw USD</small>
        <button disabled={downloading} onClick={download}>Export displayed bars</button></div>
      {exportError&&<p role="alert">{exportError}</p>}
      <Chart key={range} bars={bars} symbol={item.symbol} indicator={indicator} setIndicator={setIndicator} candle={candle} setCandle={setCandle}/></>}
  </section>;
}
