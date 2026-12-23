"use client";
import {useWorkspace, WorkspacePicker} from "./workspace-selection";

import PriceHistory from "./price-history";
import { useEffect, useState } from "react";

function number(value, digits = 2) {
  if (value == null) return "Unavailable";
  return Number(value).toLocaleString("en-US", {minimumFractionDigits: digits, maximumFractionDigits: digits});
}

function Quote({item, remove, api, workspace}) {
  const [show,setShow] = useState(false);
  return <article className="quote">
    <div><strong>{item.symbol}</strong><small>{item.instrument_name}</small></div>
    {item.price == null ? <span>No price available</span> : <>
      <div><small>Close · {item.currency_code}</small>{number(item.price)}</div>
      <div><small>Change</small>{number(item.change)} {item.percent_change != null && "("+number(item.percent_change)+"%)"}</div>
      <div><small>Volume</small>{number(item.volume,0)}</div>
    </>}
    <div className="actions">
      <button aria-expanded={show} onClick={() => setShow(!show)}>{show?"Close chart":"Chart"} {item.symbol}</button>
      <button onClick={remove}>Remove {item.symbol}</button>
    </div>
    {show && <PriceHistory api={api} workspace={workspace} item={item}/>}
    {item.provider_status==="degraded"&&<small>Refresh failed · Last validated snapshot</small>}
    {item.price != null && <details>
      <summary>{item.source} · {item.freshness_status} · {new Date(item.bar_time).toISOString().slice(0,10)} UTC</summary>
      <small>Raw daily close · {new Date(item.bar_time).toISOString()} · Snapshot {item.data_snapshot_id}</small>
    </details>}
  </article>;
}

function List({list, directory, index, count, change, api, workspace}) {
  const [confirm,setConfirm] = useState(false);
  const [filter,setFilter] = useState("");
  const path = "/watchlists/"+list.watchlist_id;
  const available = directory.filter(item =>
    !list.items.some(row => row.instrument_id === item.instrument_id) &&
    (item.symbol+" "+item.instrument_name).toLowerCase().includes(filter.trim().toLowerCase()));
  return <section className="panel watch">
    <div className="row">
      <h2>{list.name}</h2>
      <div className="actions">
        <button disabled={!index} onClick={() => change(path,"PATCH",{display_order:index-1})}>Move up</button>
        <button disabled={index===count-1} onClick={() => change(path,"PATCH",{display_order:index+1})}>Move down</button>
      </div>
    </div>
    {list.items.length===0 && <p>No instruments tracked yet.</p>}
    {list.items.map(item => <Quote api={api} workspace={workspace} key={item.instrument_id} item={item}
      remove={() => change(path+"/items/"+item.instrument_id,"DELETE")}/>)}
    {directory.length>0 && <div className="inset">
      <label>Find an instrument<input type="search" placeholder="Symbol or name" value={filter} onChange={e => setFilter(e.target.value)}/></label>
      <div className="actions">{available.map(item =>
        <button key={item.instrument_id} onClick={() => change(path+"/items","POST",{instrument_id:item.instrument_id})}>
          Add {item.symbol} · {item.instrument_name}
        </button>)}
        {!available.length && <small>No more matching instruments.</small>}
      </div>
    </div>}
    <details><summary>Manage {list.name}</summary>
      <form key={list.name} onSubmit={e => {
        e.preventDefault();
        change(path,"PATCH",{name:e.currentTarget.elements.namedItem("name").value});
      }}>
        <label>List name<input required name="name" maxLength={160} defaultValue={list.name}/></label>
        <button>Rename watchlist</button>
      </form>
      {confirm ? <>
        <p>Delete {list.name} and its {list.items.length} tracked instruments from your watchlists?</p>
        <div className="actions">
          <button className="danger" onClick={() => change(path,"DELETE")}>Confirm deletion</button>
          <button onClick={() => setConfirm(false)}>Cancel</button>
        </div>
      </> : <button onClick={() => setConfirm(true)}>Delete watchlist</button>}
    </details>
  </section>;
}

function PersonalLists({api,workspace}) {
  const [data,setData] = useState(null);
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [name,setName] = useState("");
  const suffix = "?workspace_id="+workspace;
  useEffect(() => {
    let active = true;
    Promise.all([api("/watchlists"+suffix),api("/instruments"+suffix)])
      .then(([lists,directory]) => { if (active) setData({lists,directory}); })
      .catch(() => { if (active) setError("Cannot load watchlists. Refresh to retry."); });
    return () => {active=false;};
  },[api,suffix]);

  async function change(path,method,body) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await api(path+suffix,method,body);
      if (path==="/watchlists") setName("");
      try {
        const lists = await api("/watchlists"+suffix);
        setData({...data,lists});
      } catch {
        setData(null);
        setError("Change saved. Refresh to reload your lists.");
      }
    } catch (e) {setError(e instanceof TypeError ? "Connection interrupted. Refresh to verify changes." : e.message);}
    finally {setBusy(false);}
  }

  return <>
    {error && <p role="alert">{error}</p>}
    {!data && !error && <p role="status">Loading watchlists…</p>}
    {data && <fieldset disabled={busy} className="watchlists">
      <form className="actions" onSubmit={e => {e.preventDefault(); change("/watchlists","POST",{name});}}>
        <label>New watchlist<input required maxLength={160} value={name} onChange={e => setName(e.target.value)}/></label>
        <button disabled={!name.trim()}>Create watchlist</button>
      </form>
      {!data.directory.length && <p>No demo instruments loaded. Market prices are unavailable.</p>}
      {data.lists.map((list,index) => <List api={api} workspace={workspace} key={list.watchlist_id} list={list} directory={data.directory}
        index={index} count={data.lists.length} change={change}/>)}
    </fieldset>}
  </>;
}

export default function Watchlists({api, selection}) {
  const {spaces, failed, id} = useWorkspace({api, ...selection});
  return <>
    <p className="subtle">Private lists · Synthetic demo data only · No live prices</p>
    {failed && <p role="alert">Cannot load workspaces. Refresh to retry.</p>}
    {spaces?.length===0 && <p>Create or join a workspace to track instruments.</p>}
    {spaces?.length > 0 && <>
      <WorkspacePicker label="Watchlist workspace" spaces={spaces} id={id} choose={selection.choose}/>
      {id && <PersonalLists key={id} api={api} workspace={id}/>}
    </>}
  </>;
}
