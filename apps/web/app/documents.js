"use client";

import {useEffect, useState} from "react";

const types={".txt":"text/plain",".md":"text/markdown",".pdf":"application/pdf",".csv":"text/csv"};

function IndexJob({api,path,suffix,item,enabled}) {
  const [job,setJob]=useState(item.indexing);
  const [error,setError]=useState("");
  const [pending,setPending]=useState(false);
  const [reload,setReload]=useState(0);
  const active=["queued","running","retry_wait"].includes(job?.status);
  useEffect(()=>{
    if(!active&&!reload)return;
    let stopped=false,timer;
    async function poll(){
      try{
        const jobs=await api(path+"/index-jobs"+suffix);
        if(stopped)return;
        const latest=jobs.find(j=>j.version_id===item.document_version_id);
        setJob(latest);setError("");
        if(["queued","running","retry_wait"].includes(latest?.status))timer=setTimeout(poll,2500);
      }catch{if(!stopped)setError("Cannot refresh progress. Try again.");}
    }
    poll();
    return ()=>{stopped=true;clearTimeout(timer);};
  },[api,path,suffix,item.document_version_id,active,reload]);
  async function change(action){
    setPending(true);setError("");
    try{
      await api(path+action,"POST");
      setReload(n=>n+1);
    }catch(e){setError(e.message);}
    finally{setPending(false);}
  }
  return <>
    {job&&<div>
      <small role="status">Semantic index · {job.status.replaceAll("_"," ")} · {job.done} of {job.total} excerpts processed</small>
      {active&&<><progress value={job.done} max={job.total} aria-label="Index progress"/><small>The operations worker must be running. Search uses only fully published vectors.</small></>}
      {job.error&&<small>{job.error.replaceAll("_"," ")}</small>}
    </div>}
    <div className="actions">
      {active?<button disabled={pending} onClick={()=>change("/index-jobs/"+job.job_id+"/cancel"+suffix)}>Cancel indexing</button>:
        enabled&&(["failed","cancelled"].includes(job?.status)?
          <button disabled={pending} onClick={()=>change("/retry-processing"+suffix+"&job_id="+job.job_id)}>Retry indexing</button>:
          <button disabled={pending} onClick={()=>change("/reindex"+suffix+"&background=true")}>{job?"Rebuild semantic index":"Index for semantic search"}</button>)}
      {(job||error)&&<button disabled={pending} onClick={()=>setReload(n=>n+1)}>Refresh progress</button>}
    </div>
    {error&&<p role="alert">{error}</p>}
  </>;
}

function Excerpts({rows}) {
  if(!rows.length) return <p role="status">No matching excerpts.</p>;
  return rows.map(row=><article className="excerpt" key={row.document_chunk_id}>
    <strong>{row.title}</strong>
    <small>Version {row.version_number} · {row.mime_type==="text/csv"?"Data row":row.mime_type==="application/pdf"?"PDF page":"Text page"} {row.page_number} · Characters {row.character_start+1}–{row.character_end}</small>
    {row.ranks&&<small>Keyword rank {row.ranks.keyword||"—"} · Semantic rank {row.ranks.semantic||"—"}</small>}
    <p>{row.quote_start==null?row.text_content:<>
      {Array.from(row.text_content).slice(0,row.quote_start-row.character_start).join("")}
      <mark>{Array.from(row.text_content).slice(row.quote_start-row.character_start,row.quote_end-row.character_start).join("")}</mark>
      {Array.from(row.text_content).slice(row.quote_end-row.character_start).join("")}
    </>}</p>
    <details><summary>Source identifiers</summary>
      <small>Document {row.document_id}</small>
      <small>Version {row.document_version_id}</small>
      <small>Excerpt {row.document_chunk_id}</small>
    </details>
  </article>);
}

export default function Documents({api,workspace}) {
  const suffix="?workspace_id="+workspace;
  const [items,setItems]=useState(null);
  const [policy,setPolicy]=useState(null);
  const [offset,setOffset]=useState(0);
  const [revision,setRevision]=useState(0);
  const [preview,setPreview]=useState(null);
  const [message,setMessage]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [mode,setMode]=useState("keyword");
  useEffect(()=>{
    let active=true;
    setItems(null);
    Promise.all([api("/documents"+suffix+"&offset="+offset),api("/documents/capabilities"+suffix)])
      .then(([rows,config])=>{if(active){setItems(rows);setPolicy(config);}})
      .catch(()=>{if(active)setError("Document library unavailable. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,suffix,revision,offset]);

  async function run(action){
    if(busy)return;
    setBusy(true);setError("");setMessage("");setPreview(null);
    try{await action();}
    catch(e){setError(e.message||"Could not load documents.");}
    finally{setBusy(false);}
  }

  function upload(e,item){
    e.preventDefault();
    const form=e.currentTarget;
    const file=form.elements.namedItem("document").files[0];
    run(async()=>{
      const ext=policy.formats.find(k=>file?.name.toLowerCase().endsWith(k));
      if(!file?.size||!ext) throw new Error("Choose a nonempty supported file.");
      if(file.size>policy.max_bytes) throw new Error("File exceeds this library’s upload limit.");
      const version=item?"&document_id="+item.document_id+"&expected_version="+item.version_number:"";
      const result=await api("/documents"+suffix+version,"POST",file,{"Content-Type":types[ext],"X-Document-Name":encodeURIComponent(file.name)});
      form.reset();
      setMessage(result.duplicate?"Already indexed. No duplicate created.":"Indexed for keyword search. Semantic search requires a separate indexing step.");
      setOffset(0);setRevision(n=>n+1);
    });
  }

  function view(id,page,version){
    run(async()=>{
      const rows=await api("/documents/"+id+"/chunks"+suffix+"&offset="+page+"&version="+version);
      setPreview({rows,id,page,version});
    });
  }

  function search(e){
    e.preventDefault();
    const query=e.currentTarget.elements.namedItem("query").value.trim();
    const filters=Object.fromEntries([...new FormData(e.currentTarget)].filter(([k,v])=>k!=="query"&&v));
    const ask=e.nativeEvent.submitter?.value==="ask";
    run(async()=>{
      const path=ask?"/ask":mode==="hybrid"?"/hybrid-search":mode==="semantic"?"/semantic-search":"/search";
      const result=await api("/documents"+path+suffix,"POST",ask?{...filters,query,semantic:mode==="semantic",hybrid:mode==="hybrid"}:{...filters,query});
      setPreview(ask?{rows:result.citations,answer:result.answer,model:result.model,ask:true}:{rows:result});
    });
  }

  return <>
    <p className="subtle">Private workspace library · Use synthetic samples only. No malware scanning. Semantic indexing, semantic search and quote selection use local Ollama.</p>
    <fieldset disabled={busy} className="columns">
      <section className="panel library">
        <h2>Add a document</h2>
        {policy?.upload_enabled?<form onSubmit={e=>upload(e)}>
          <label>Document file<input type="file" name="document" accept={policy.formats.join(",")} required/></label>
          <small>{policy.formats.join(", ")} · Maximum {policy.max_bytes.toLocaleString()} bytes · PDFs require selectable text</small>
          <button>Upload document</button>
        </form>:policy&&<p>Uploads are disabled in this environment.</p>}
        <p role="status">{busy?"Working…":message}</p>
        {error&&<p role="alert">{error}</p>}
        <h2>My documents</h2>
        {items?.length===0&&<p>{offset?"No more documents.":"Upload a sample to start."}</p>}
        {items?.map(item=>{
          const id=item.document_id;
          const path="/documents/"+id;
          return <article className="excerpt" key={id}>
            <div className="row"><span>{item.title}<small>Version {item.version_number} · {item.size_bytes} bytes · {new Date(item.version_date).toLocaleDateString()}</small></span>
              <button onClick={()=>view(id,0,item.version_number)}>Preview</button></div>
            <div className="actions">
              <button onClick={()=>run(async()=>setPreview({id,versions:await api(path+"/versions"+suffix)}))}>Versions</button>
            </div>
            {(policy.semantic||item.indexing)&&<IndexJob key={item.document_version_id} api={api} item={item} path={path} suffix={suffix} enabled={policy.semantic}/>}
            <small>{[item.publisher,item.document_type?.replaceAll("_"," "),...(item.tags||[])].filter(Boolean).join(" · ")}</small>
            <details><summary>Manage document</summary>
              <form onSubmit={e=>{
                e.preventDefault();
                const metadata=Object.fromEntries(new FormData(e.currentTarget));
                metadata.tags=metadata.tags.split(",").map(s=>s.trim()).filter(Boolean);
                run(async()=>{await api(path+suffix,"PATCH",metadata);setRevision(n=>n+1);setMessage("Document details saved.");});
              }}>
                <label>Document title<input name="title" required maxLength={240} defaultValue={item.title}/></label>
                <label>Publisher<input name="publisher" maxLength={200} defaultValue={item.publisher||""}/></label>
                <label>Document category<select name="document_type" defaultValue={item.document_type||"user_document"}>
                  {["user_document","filing","earnings_report","transcript","research_note","news","dataset","other"].map(t=><option key={t} value={t}>{t.replaceAll("_"," ")}</option>)}
                </select></label>
                <label>Tags, separated by commas<input name="tags" defaultValue={item.tags?.join(", ")||""}/></label>
                <small>Up to 12 tags, 40 characters each.</small>
                <button>Save title and metadata</button>
              </form>
              {policy.upload_enabled&&<form onSubmit={e=>upload(e,item)}>
                <label>Replacement file<input type="file" name="document" accept={policy.formats.join(",")} required/></label>
                <small>Earlier versions remain available for preview. Search uses only the newest version.</small>
                <button>Save new version</button>
              </form>}
            </details>
          </article>;
        })}
        {(offset>0||items?.length===25)&&<div className="actions">
          <button disabled={!offset} onClick={()=>setOffset(offset-25)}>Previous documents</button>
          <button disabled={items?.length!==25} onClick={()=>setOffset(offset+25)}>More documents</button>
        </div>}
      </section>
      <section className="panel library">
        <h2>Find evidence</h2>
        <form onSubmit={search}>
          <label>Keywords or question<input required maxLength={160} name="query" type="search"/></label>
          <label>Source format<select name="mime_type" onChange={()=>setPreview(null)}>
            <option value="">All formats</option>
            {Object.entries(types).map(([ext,mime])=><option key={mime} value={mime}>{ext.slice(1).toUpperCase()}</option>)}
          </select></label>
          <label>Filter by tag<input name="tag" maxLength={40} onChange={()=>setPreview(null)}/></label>
          <label>Source document<select name="document_id" onChange={()=>setPreview(null)}>
            <option value="">All private documents</option>
            {items?.map(d=><option key={d.document_id} value={d.document_id}>{d.title} · v{d.version_number}</option>)}
          </select></label>
          {policy?.semantic&&<label>Search mode<select value={mode} onChange={e=>{setMode(e.target.value);setPreview(null);}}>
            <option value="keyword">Keywords</option><option value="semantic">Semantic</option><option value="hybrid">Hybrid</option>
          </select></label>}
          <small>{mode==="hybrid"?"Combines keyword and semantic rankings. Only indexed sources contribute semantic matches.":mode==="semantic"?"Up to five nearby passages in indexed versions. Similarity does not establish relevance.":"Up to 25 excerpts containing all terms. Try a short phrase."}</small>
          <button value="search">Search documents</button>
          {policy?.answers?<button value="ask">Ask local model for a quote</button>:<small>Activate a local chat model to select a supporting quote.</small>}
        </form>
        {preview?.versions?<><h3>Version history</h3>{preview.versions.map(v=><div className="row" key={v.document_version_id}>
          <span>Version {v.version_number}{v.is_active?" · Current":""}<small>{v.mime_type} · {new Date(v.version_date).toLocaleString()}</small></span>
          <button onClick={()=>view(preview.id,0,v.version_number)}>View version {v.version_number}</button>
        </div>)}</>:preview&&<>
          <h3>{preview.id?"Document preview":preview.ask?"Selected evidence":"Search results"}</h3>
          {preview.answer&&<><blockquote>{preview.answer}</blockquote><small>Selected by {preview.model} · Check the source below.</small></>}
          {preview.ask&&!preview.answer?<p>No verified supporting quote found.</p>:<Excerpts rows={preview.rows}/>}
          {preview.id&&<div className="actions">
            {preview.page>0&&<button onClick={()=>view(preview.id,preview.page-25,preview.version)}>Previous excerpts</button>}
            {preview.rows.length===25&&<button onClick={()=>view(preview.id,preview.page+25,preview.version)}>More excerpts</button>}
          </div>}
        </>}
      </section>
    </fieldset>
  </>;
}
