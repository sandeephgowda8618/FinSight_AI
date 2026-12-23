"use client";

import {Collections,Tools,Calculation} from "./analyst";
import {useState,useEffect} from "react";

function SourceContext({item,api,suffix}){
  const [context,setContext]=useState(null);
  const [error,setError]=useState(false);
  async function open(){
    setError(false);
    if(context){setContext(null);return;}
    try{
      const row=await api("/documents/"+item.document+"/chunks/"+item.chunk+suffix);
      const start=item.quote_start==null?Array.from(row.text_content.split(item.quote)[0]).length:item.quote_start-row.character_start;
      const chars=Array.from(row.text_content),end=start+Array.from(item.quote).length;
      if(row.document_version_id!==item.version_id||row.page_number!==item.page||chars.slice(start,end).join("")!==item.quote)throw Error();
      setContext({before:chars.slice(0,start).join(""),after:chars.slice(end).join("")});
    }catch{setError(true);}
  }
  return <>
    <button onClick={open} aria-expanded={!!context}>{context?"Hide source":"Inspect source"}</button>
    {error&&<small role="alert">Source unavailable or changed. Refresh to check access.</small>}
    {context&&<p>{context.before}<mark>{item.quote}</mark>{context.after}</p>}
  </>;
}

function Citations({items,api,suffix}){
  return items.map((item,i)=>item.unavailable?
    <p key={i} className="subtle">Source changed or unavailable. Regenerate to check the latest evidence.</p>:
    <figure key={item.chunk} className="source">
      <blockquote>{item.quote}</blockquote>
      <figcaption>{item.title} · v{item.version} · {item.mime==="text/csv"?"Data row":"Page"} {item.page}{item.quote_start!=null&&" · Characters "+(item.quote_start+1)+"–"+item.quote_end}</figcaption>
      <SourceContext item={item} api={api} suffix={suffix}/>
      <details><summary>Source identifiers</summary>
        <small>Document {item.document}</small><small>Version {item.version_id}</small><small>Excerpt {item.chunk}</small>
      </details>
    </figure>);
}

function download(blob,name){
  const link=document.createElement("a");
  link.href=URL.createObjectURL(blob);
  link.download=name;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),10000);
}

function Report({report,exportReport,archive,api,suffix,busy}) {
  const [format,setFormat]=useState("txt");
  const [confirm,setConfirm]=useState(false);
  return <article>
    <small>{report.report_type==="risk_analysis"?"Portfolio risk":"Research"} report · {new Date(report.as_of_at).toLocaleString()}</small>
    <h2>{report.title}</h2>
    <p>{report.conversation}</p>
    <div className="actions">
      <label>Report format<select disabled={busy} value={format} onChange={e=>setFormat(e.target.value)}>
        <option value="txt">Plain text</option><option value="html">Printable HTML</option>
        <option value="csv">CSV table</option><option value="json">Structured JSON</option>
      </select></label>
      <button disabled={busy} onClick={()=>exportReport(format)}>Download report</button>
      {!confirm?<button disabled={busy} onClick={()=>setConfirm(true)}>Archive report</button>:<>
        <small>Remove from saved reports? The report and audit history will be retained.</small>
        <button disabled={busy} onClick={archive}>Confirm report archive</button>
        <button onClick={()=>setConfirm(false)}>Cancel</button>
      </>}
    </div>
    {format==="html"&&<small>Open the downloaded file and choose Print to save a PDF.</small>}
    {report.sections.map((s,i)=><section key={i}>
      <h3>{s.question}</h3>
      {s.metrics?Object.entries(s.metrics).map(([label,value])=><div className="row" key={label}>
        <span>{label.replaceAll("_"," ")}</span><strong>{String(value)}</strong>
      </div>):s.calculation?<Calculation data={s.calculation}/>:<small>{s.model||"Retrieved passages"}</small>}
      <Citations api={api} suffix={suffix} items={s.citations}/>
    </section>)}
  </article>;
}

export default function Research({api,workspace}){
  const suffix="?workspace_id="+workspace;
  const [collections,setCollections]=useState([]);
  const [scope,setScope]=useState("");
  const [tag,setTag]=useState("");
  useEffect(()=>{
    let active=true;
    api("/research/collections"+suffix).then(rows=>{if(active)setCollections(rows);}).catch(()=>{if(active)setNotice("Collections unavailable. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,suffix]);
  const [threads,setThreads]=useState([]);
  const [reports,setReports]=useState([]);
  const [policy,setPolicy]=useState({});
  const [view,setView]=useState(null);
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState("");
  const [filter,setFilter]=useState("");
  const [live,setLive]=useState(null);
  const [confirm,setConfirm]=useState(false);
  const [prompt,setPrompt]=useState("");
  const [mode,setMode]=useState("excerpts");
  const [retrieval,setRetrieval]=useState("keyword");
  const path=view?.id?"/conversations/"+view.id:"";

  useEffect(()=>{
    let active=true;
    Promise.all([api("/conversations"+suffix),api("/reports"+suffix),api("/documents/capabilities"+suffix)])
      .then(([rows,saved,capabilities])=>{
        if(active){setThreads(rows);setReports(saved);setPolicy(capabilities);}
      }).catch(()=>{if(active)setNotice("Research history unavailable. Refresh to retry.");});
    return ()=>{active=false;};
  },[api,suffix]);

  async function run(action){
    if(busy)return;
    setBusy(true);setNotice("");
    try{await action();}
    catch(e){setNotice(e.message||"Request failed. Refresh and retry.");}
    finally{setBusy(false);setLive(null);}
  }
  async function open(id,reset=false){
    const thread=await api("/conversations/"+id+suffix);
    if(reset){setPrompt("");setConfirm(false);}
    setView({...thread,id});
  }
  async function loadReport(id){
    setView({report:await api("/reports/"+id+suffix)});
  }
  function create(e){
    e.preventDefault();
    const form=e.currentTarget;
    const title=form.elements.namedItem("title").value;
    run(async()=>{
      const created=await api("/conversations"+suffix,"POST",{title});
      setThreads([created,...threads]);form.reset();setFilter("");
      await open(created.conversation_id,true);
    });
  }
  function manage(e,report){
    e.preventDefault();
    const title=e.currentTarget.elements.namedItem("title").value;
    run(async()=>{
      if(report){
        const saved=await api("/reports"+suffix,"POST",{title,conversation_id:view.id});
        setReports([saved,...reports]);
        await loadReport(saved.report_id);
      }else{
        await api(path+suffix,"PATCH",{title});
        setThreads(await api("/conversations"+suffix));
        await open(view.id);
      }
    });
  }
  function send(retry){
    run(async()=>{
      const url=path+"/messages"+(retry?"/"+retry+"/regenerate":"")+suffix;
      const response=await api(url,"POST",retry?undefined:{query:prompt,mode,collection_id:scope||undefined,tag:tag.trim()||undefined,semantic:retrieval==="semantic",hybrid:retrieval==="hybrid"});
      const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
      let pending="",end="";
      try{
        while(true){
          const {done,value}=await reader.read();
          if(done)break;
          pending+=value;
          const lines=pending.split("\n");
          pending=lines.pop();
          for(const item of lines){
            const event=JSON.parse(item);
            if(event.event==="started"){setLive([]);if(!retry)setPrompt("");}
            if(event.event==="citation")setLive(old=>[...(old||[]),event.citation]);
            if(["failed","completed","cancelled"].includes(event.event))end=event.event;
          }
        }
      }finally{
        reader.releaseLock();
        await open(view.id);
      }
      if(!end)setNotice("Response interrupted. Check the saved history.");
      else if(end==="failed")setNotice("Response failed. Check local services and retry.");
    });
  }
  async function stop(){
    try{
      await api(path+"/generation/stop"+suffix,"POST");
      setNotice("Generation cancelled. Any pending model output will be discarded.");
      setLive(null);
      if(!busy)await open(view.id);
    }catch{setNotice("Could not confirm cancellation. Refresh to check.");}
  }
  const hasEvidence=view?.messages?.some(m=>m.calculation||m.citations.some(r=>!r.unavailable));
  const matches=t=>t.title.toLowerCase().includes(filter.trim().toLowerCase());
  return <div className="research">
    <aside className="panel">
      <Collections api={api} suffix={suffix} rows={collections} busy={busy} run={run}
        update={(rows,id)=>{setCollections(rows);setScope(id);setNotice("Collection saved and selected for new questions.");}}/>
      <h2>Conversations</h2>
      <form onSubmit={create}>
        <label>Conversation title<input name="title" required maxLength={300}/></label>
        <button disabled={busy}>Start conversation</button>
      </form>
      <label>Find by title<input type="search" value={filter} onChange={e=>setFilter(e.target.value)}/></label>
      {threads.filter(matches).map(t=><button className="thread" key={t.conversation_id}
        aria-pressed={t.conversation_id===view?.id} disabled={busy} onClick={()=>run(()=>open(t.conversation_id,true))}>{t.title}</button>)}
      <h3>Saved reports</h3>
      {!reports.length&&<small>Save a report from a conversation or a stress run in Performance.</small>}
      {reports.filter(matches).map(r=><button className="thread" key={r.report_id}
        aria-pressed={r.report_id===view?.report?.report_id} disabled={busy} onClick={()=>run(()=>loadReport(r.report_id))}>{r.title}</button>)}
    </aside>
    <section className="panel">
      {notice&&<p role="status">{notice}</p>}
      {!view?<><h2>Research your documents</h2><p>Upload a synthetic sample in Documents, then start a private conversation. Each passage links to a source version. Check the context before using it.</p></>:
       view.report?<Report key={view.report.report_id} api={api} suffix={suffix} report={view.report} busy={busy}
       archive={()=>run(async()=>{
         await api("/reports/"+view.report.report_id+"/archive"+suffix,"PATCH");
         setReports(reports.filter(r=>r.report_id!==view.report.report_id));setView(null);setNotice("Report archived.");
       })}
       exportReport={format=>run(async()=>{
         download(await api("/reports/"+view.report.report_id+"/exports"+suffix+"&format="+format,"POST"),"research-report."+format);
       })}/>:
       <div key={view.id}>
         <h2>{view.title}</h2>
         <details><summary>Manage conversation</summary>
           <form onSubmit={e=>manage(e,false)}>
             <label>New title<input name="title" defaultValue={view.title} required maxLength={300}/></label>
             <button disabled={busy}>Rename conversation</button>
           </form>
           {confirm?<div className="actions">
             <small>Archive this conversation? Records and saved reports are retained.</small>
             <button disabled={busy} onClick={()=>run(async()=>{
               await api(path+suffix,"DELETE");setView(null);setThreads(threads.filter(t=>t.conversation_id!==view.id));
             })}>Confirm archive</button>
             <button onClick={()=>setConfirm(false)}>Cancel</button>
           </div>:<button disabled={busy} onClick={()=>setConfirm(true)}>Archive conversation</button>}
         </details>
         {view.messages.map(m=>m.role==="user"?<p key={m.message_id} className="inset">{m.content}
           {m.collection_id&&<small>Collection · {collections.find(c=>c.collection_id===m.collection_id)?.name||"Unavailable"}</small>}
           {m.tag&&<small>Tag · {m.tag}</small>}</p>:
           <article key={m.message_id} className="answer">
             {m.calculation?<><Calculation data={m.calculation}/><Citations items={m.citations} api={api} suffix={suffix}/></>:<>
             <small>Response {m.generation_number} · {m.model||"Document retrieval"} · {m.hybrid?"Hybrid":m.semantic?"Semantic":"Keywords"}</small>
             {m.status!=="completed"?<p>{m.status}</p>:m.citations.length?<Citations api={api} suffix={suffix} items={m.citations}/>:<p>No verified evidence found. Try different terms.</p>}</>}
             <div className="actions">
               {m.calculation?null:m.status==="streaming"?<button onClick={stop}>Stop generation</button>:
                <button disabled={busy} onClick={()=>send(m.message_id)}>Regenerate</button>}
               {m.status==="completed"&&["helpful","unhelpful"].map(rating=><button key={rating} disabled={busy}
                 aria-pressed={m.rating===rating} onClick={()=>run(async()=>{
                   await api("/analysis/feedback"+suffix,"POST",{rating,message_id:m.message_id});
                   await open(view.id);
                 })}>{rating==="helpful"?"Helpful":"Unhelpful"}</button>)}
             </div>
             {m.status==="completed"&&<details>
               <summary>{m.rating==="report_issue"?"Issue recorded":"Flag an issue"}</summary>
               <form onSubmit={e=>{
                 e.preventDefault();
                 const comment=e.currentTarget.elements.comment.value;
                 run(async()=>{
                   await api("/analysis/feedback"+suffix,"POST",{message_id:m.message_id,rating:"report_issue",comment});
                   await open(view.id);
                 });
               }}>
                 <label>Issue details<textarea name="comment" maxLength={1000} required defaultValue={m.comment||""}/></label>
                 <small>Saved privately with this response. Replaces the previous rating.</small>
                 <button disabled={busy}>Save issue</button>
               </form>
             </details>}
           </article>)}
         {live&&<div aria-live="polite"><p>Checking sources…</p><Citations api={api} suffix={suffix} items={live}/><button onClick={stop}>Stop generation</button></div>}
         <Tools messages={view.messages} api={api} suffix={suffix} conversation={view.id} run={run} busy={busy} refresh={open}/>
         <form onSubmit={e=>{e.preventDefault();send();}}>
           <label>Evidence collection<select disabled={busy} value={scope} onChange={e=>setScope(e.target.value)}>
             <option value="">All private documents</option>
             {collections.map(c=><option key={c.collection_id} value={c.collection_id}>{c.name} · {c.documents.length} documents</option>)}
           </select></label>
           <label>Evidence tag<input disabled={busy} value={tag} onChange={e=>setTag(e.target.value)} maxLength={40}/></label>
           <label>Research question<textarea rows={3} value={prompt} onChange={e=>setPrompt(e.target.value)} disabled={busy} maxLength={500} required/></label>
           <label>Response style<select disabled={busy} value={mode} onChange={e=>setMode(e.target.value)}>
             <option value="excerpts">Matching passages</option>
             {policy.answers&&<option value="model">Local model-selected quotes</option>}
           </select></label>
           {policy.semantic&&<label>Retrieval mode<select disabled={busy} value={retrieval} onChange={e=>setRetrieval(e.target.value)}>
             <option value="keyword">Keywords</option><option value="semantic">Semantic</option><option value="hybrid">Hybrid</option>
           </select></label>}
           <small>Private library only · Up to four sources. Matching passages use search. Model mode sends selected passages to local Ollama.</small>
           <button disabled={busy||!prompt.trim()}>Send question</button>
         </form>
         {hasEvidence&&<form onSubmit={e=>manage(e,true)}>
           <label>Report title<input name="title" defaultValue={view.title+" — Evidence"} required maxLength={300}/></label>
           <small>Include the latest verified answers and saved calculations.</small>
           <button disabled={busy}>Save research report</button>
         </form>}
       </div>}
    </section>
  </div>;
}
