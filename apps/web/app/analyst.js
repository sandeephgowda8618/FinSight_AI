"use client";

import {useEffect,useRef,useState} from "react";

export function Collections({api,suffix,rows,update,busy,run}){
  const [id,setId]=useState("");
  const [chosen,setChosen]=useState([]);
  const [offset,setOffset]=useState(0);
  const [docs,setDocs]=useState([]);
  const [failed,setFailed]=useState(false);
  const current=rows.find(r=>r.collection_id===id);
  useEffect(()=>{
    let active=true;
    setDocs([]);setFailed(false);
    api("/documents"+suffix+"&offset="+offset).then(data=>{if(active)setDocs(data);})
      .catch(()=>{if(active)setFailed(true);});
    return ()=>{active=false;};
  },[api,suffix,offset]);
  function select(next){
    setId(next);
    setChosen(rows.find(r=>r.collection_id===next)?.documents||[]);
  }
  function save(e){
    e.preventDefault();
    const body={...Object.fromEntries(new FormData(e.currentTarget)),documents:chosen,updated_at:current?.updated_at};
    run(async()=>{
      const saved=await api("/research/collections"+(id?"/"+id:"")+suffix,id?"PATCH":"POST",body);
      const fresh=await api("/research/collections"+suffix);
      update(fresh,saved.collection_id);
      setId(saved.collection_id);
    });
  }
  return <details>
    <summary>Manage collections</summary>
    <fieldset disabled={busy}>
      <legend>Private documents</legend>
      <label>Edit collection<select value={id} onChange={e=>select(e.target.value)}>
        <option value="">New collection</option>
        {rows.map(r=><option value={r.collection_id} key={r.collection_id}>{r.name}</option>)}
      </select></label>
      <form key={id} onSubmit={save}>
        <label>Collection name<input required name="name" defaultValue={current?.name} maxLength={180}/></label>
        <label>Description<textarea name="description" rows={2} maxLength={500} defaultValue={current?.description}/></label>
        {failed&&<p role="alert">Document list unavailable. Refresh to retry.</p>}
        {docs.map(d=><label className="choice" key={d.document_id}>
          <input type="checkbox" checked={chosen.includes(d.document_id)}
            onChange={e=>setChosen(e.target.checked?[...chosen,d.document_id]:chosen.filter(k=>k!==d.document_id))}/>
          {d.title} · v{d.version_number} {d.tags?.join(", ")}
        </label>)}
        <div className="actions">
          {!!offset&&<button type="button" onClick={()=>setOffset(offset-25)}>Previous</button>}
          {docs.length===25&&<button type="button" onClick={()=>setOffset(offset+25)}>More documents</button>}
        </div>
        <small>{chosen.length} of 100 selected · Searches use current versions.</small>
        <button disabled={failed||chosen.length>100}>Save collection</button>
      </form>
    </fieldset>
  </details>;
}

export function Calculation({data}){
  return <section className="source">
    <strong>{data.symbol} · {Number(data.value).toLocaleString("en-US",{maximumFractionDigits:6})} {data.unit}</strong>
    {data.evidence_message_id&&<small>Evidence comparison · Sources below are separate from the price calculation.</small>}
    <p>{data.method} · v{data.version}</p>
    <small>{data.start} to {data.end} · {data.observations} observations</small>
    <p>First {Number(data.first)} · Last {Number(data.last)} · Low {Number(data.low)} · High {Number(data.high)} USD</p>
    <small>{data.assumptions} · Snapshot {data.snapshot_id}</small>
  </section>;
}

export function Tools({api,suffix,conversation,run,busy,refresh,messages}){
  const [tools,setTools]=useState([]);
  const retry=useRef(null);
  useEffect(()=>{
    let active=true;
    api("/analysis/tools"+suffix).then(rows=>{if(active)setTools(rows);}).catch(()=>{if(active)setTools([]);});
    return ()=>{active=false;};
  },[api,suffix]);
  function submit(e){
    e.preventDefault();
    const {code,...fields}=Object.fromEntries(new FormData(e.currentTarget));
    if(!fields.evidence_message_id)delete fields.evidence_message_id;
    const signature=JSON.stringify([conversation,code,fields]);
    if(retry.current?.signature!==signature)retry.current={signature,reference:crypto.randomUUID()};
    run(async()=>{
      await api("/analysis/tools/"+code+"/execute"+suffix,"POST",{...fields,conversation_id:conversation,reference:retry.current.reference});
      await refresh(conversation);
      retry.current=null;
    });
  }
  return <details>
    <summary>Market calculations</summary>
    {!tools.length?<p>No market tools available.</p>:<form onSubmit={submit}>
      <small>Uses the current synthetic USD snapshot independently of document filters. Choose two weekday closes ending by 6 January 2026.</small>
      <label>Research template<select name="evidence_message_id">
        <option value="">Market calculation only</option>
        {messages.filter(m=>!m.calculation&&m.citations.length&&m.citations.every(c=>!c.unavailable)).map(m=>
          <option key={m.message_id} value={m.message_id}>Compare with {messages.find(q=>q.message_id===m.parent_message_id)?.content?.slice(0,60)} · {m.citations.length} sources · {m.message_id.slice(0,6)}</option>)}
      </select></label>
      <small>Attached passages are context only. They do not determine prices or establish causation.</small>
      <div className="actions">
        <label>Calculation<select name="code">{tools.map(t=><option key={t.code} value={t.code}>{t.name}</option>)}</select></label>
        <label>Demo instrument<select name="symbol"><option>DEMOA</option><option>DEMOB</option></select></label>
        <label>First close<input type="date" name="start" required defaultValue="2026-01-05"/></label>
        <label>Last close<input type="date" name="end" required defaultValue="2026-01-06"/></label>
        <button disabled={busy}>Run calculation</button>
      </div>
    </form>}
  </details>;
}
