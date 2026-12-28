"use client";

import {captionGroups} from "./caption-groups";
import Image from "next/image";
import { Scissors, X, ZoomIn, ZoomOut } from "lucide-react";
import { getActiveProfileSlug, profileUrl } from "@/lib/profile-store";
import { CLIP_API } from "./clip-api";
import { updateClipMetadata } from "./clip-management-api";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { type Clip, getPreviewUrl, posterUrl } from "./clip-api";

type Cue = {index:number; start:string; end:string; text:string};
type Track = {waveform:number[];quiet:{start:number;end:number}[];
  uncertain_words:{start:number;text:string;probability:number}[]|null;versions:{version:number;clip_id:string;status:string;duration:number;quality:string}[];editable:boolean; version:number; events:Cue[]; candidate_start:number; candidate_end:number};
type Edit = {text:string; start_cs:number; end_cs:number};
const field = "min-w-0 rounded-md border border-white/15 bg-zinc-950 px-2 py-1.5";
const button = "rounded-lg border border-white/15 px-3 py-2 text-indigo-200 hover:bg-white/5 disabled:opacity-50";
function time(value:string) {
  return Math.round(100 * value.split(":").reduce((n,v)=>60*n+Number(v),0));
}
function original(cue:Cue) {
  return {text:cue.text, start_cs:time(cue.start), end_cs:time(cue.end)};
}

export function EditingTools({clip}:{clip:Clip}) {
  const [open,setOpen] = useState(false);
  const track = useQuery({queryKey:["caption-track",clip.clip_id,clip.version],enabled:open,retry:false,
    queryFn:({signal})=>apiRequest<Track>("/clips/"+clip.clip_id+"/captions",{signal})});
  const modal=useRef<HTMLDialogElement>(null);
  const [busy,setBusy]=useState(false);
  return <>
    <button className="flex w-full items-center gap-3 rounded-xl border border-indigo-400/30 bg-indigo-400/10 p-3 text-left text-indigo-100 hover:bg-indigo-400/20"
      onClick={()=>{
        (document.getElementById("player-"+clip.clip_id) as HTMLVideoElement|null)?.pause();
        setOpen(true);modal.current?.showModal();
      }}>
      <Scissors size={17}/><span className="flex-1 font-medium">Caption timeline and framing</span><span className="text-xs">Edit v{clip.version} →</span>
    </button>
    <dialog ref={modal} aria-label="Clip editor" className="studio bg-[#0c0c12] text-zinc-100"
      onClose={()=>setOpen(false)} onCancel={e=>{if(busy)e.preventDefault()}}
      onKeyDown={e=>e.stopPropagation()} onClick={e=>e.stopPropagation()}>
      <div className="flex h-full min-h-0 flex-col">
        <div className="flex items-center gap-3 border-b border-white/10 px-4 py-2 sm:px-6">
          <Scissors className="shrink-0 text-indigo-300" size={18}/>
          <strong className="shrink-0">Clip editor</strong>
          <span className="min-w-0 flex-1 truncate text-zinc-400">{clip.title}</span>
          <span className="text-xs text-indigo-200">v{clip.version}</span>
          <button aria-label="Close editor" className={button} disabled={busy} onClick={()=>modal.current?.close()}><X size={18}/></button>
        </div>
        {open && (track.error ? <p className="m-6" role="alert">{track.error.message}</p> :
          !track.data ? <p className="m-6" role="status">Reading captions and audio…</p> :
          !track.data.editable ? <div className="space-y-4 overflow-auto p-5">
            <p>This version is queued. Manage the handoff in <Link className="underline" href="/schedule#plans">Schedule</Link> first.</p>
            <Versions clip={clip} track={track.data}/></div> :
          <Timeline clip={clip} track={track.data} busy={setBusy}/>)}
      </div>
    </dialog>
  </>;
}

type Draft = {edits:Record<number,Edit>;start:number;end:number;frame:string;center:number;normalize:boolean};
function readLocal<T>(key:string,initial:T):T {
  try { return JSON.parse(localStorage.getItem(key) ?? "null") ?? initial; }
  catch { return initial; }
}
function saveLocal(key:string,data:unknown) {
  try {
    if(data==null)localStorage.removeItem(key);
    else localStorage.setItem(key,JSON.stringify(data));
    return true;
  } catch { return false; }
}
function Versions({clip,track}:{clip:Clip;track:Track}) {
  const [other,setOther]=useState<number>();
  const version=track.versions.find(v=>v.version===other);
  if(track.versions.length<2)return null;
  return <details className="space-y-2 border-b border-white/10 pb-3">
    <summary>Version history · {track.versions.length}</summary>
    <p className="text-xs text-zinc-400">Open an earlier version to resume editing from that cut. Each version keeps its own decisions.</p>
    {track.versions.map(v=><div key={v.clip_id} className="flex flex-wrap items-center gap-3">
      <span>v{v.version} · {v.duration.toFixed(1)}s · {v.status.replaceAll("_"," ")}</span>
      {v.clip_id===clip.clip_id?<span>Current</span>:<>
        <Link className="text-indigo-300" href={"/clips?clip="+v.clip_id}>Open</Link>
        {v.quality!=="failed" && <button className="text-indigo-300" onClick={()=>setOther(v.version)}>Compare</button>}
      </>}
    </div>)}
    {version && <ComparePlayers clip={clip} peer={{url:profileUrl(CLIP_API+"/clips/"+version.clip_id+"/preview"),title:"Version "+version.version}} close={()=>setOther(undefined)}/>}
  </details>;
}

function DraftFrame({body,id}:{body:string;id:string}){
  const [settled,setSettled]=useState("");
  useEffect(()=>{
    const timer=setTimeout(()=>setSettled(body),650);
    return ()=>clearTimeout(timer);
  },[body]);
  const frame=useQuery({
    queryKey:["draft-frame",id,settled], enabled:!!settled && settled===body,retry:false,gcTime:0,refetchOnWindowFocus:false,
    queryFn:({signal})=>apiRequest<{image:string;offset:number}>("/clips/"+id+"/caption-preview",{signal,method:"POST",body:settled}),
  });
  return <div className="flex h-full flex-col items-center justify-center bg-black p-2 text-center text-xs text-zinc-300">
    {settled!==body || frame.isPending ? "Preparing preview…" : frame.error ? <span role="alert">{frame.error.message}</span> :
      <><Image alt="Draft frame with edited captions" unoptimized src={"data:image/jpeg;base64,"+frame.data.image}
        width={360} height={640} className="mx-auto mb-1 min-h-0 max-h-full w-auto object-contain"/>Draft frame · {frame.data.offset.toFixed(2)}s after trim</>}
  </div>;
}

function Timeline({clip,track,busy}:{clip:Clip;track:Track;busy:(value:boolean)=>void}) {
  const player=useRef<HTMLVideoElement>(null);
  const scroller=useRef<HTMLDivElement>(null);
  const [zoom,zoomTo]=useState(1);
  const [playTrim,setPlayTrim]=useState(false);
  const end=Math.round(100*(track.candidate_end-track.candidate_start));
  const key="clipflow:edit:1:"+getActiveProfileSlug()+":"+clip.clip_id+":"+track.version;
  const initial:Draft={edits:{},start:0,end,frame:"blur_fill",center:50,normalize:false};
  const [draft,setDraft]=useState<Draft>(()=>readLocal(key,initial));
  const [undo,setUndo]=useState<Draft[]>([]);
  const [redo,setRedo]=useState<Draft[]>([]);
  const [saved,setSaved]=useState(true);
  const [index,setIndex]=useState(()=>{const i=readLocal(key+":cue",0);return track.events[i]?i:0});
  const [showFrame,show]=useState(false);
  const [position,seekTo]=useState<number>();
  const cache=useQueryClient();
  const {edits}=draft;
  const current=track.events[index];
  const value=current && (edits[index] ?? original(current));
  const changed=Object.entries(edits).map(([i,v])=>({index:Number(i),...v}));
  const invalid=changed.some(v=>!v.text.trim() || !Number.isFinite(v.start_cs) || !Number.isFinite(v.end_cs) || v.start_cs<0 || v.end_cs>end || !(v.end_cs>v.start_cs)) ||
    draft.end-draft.start<Math.min(100,end) || draft.start<0 || draft.end>end;
  function save(next:Draft){
    setDraft(next);
    setSaved(saveLocal(key,next));
  }
  function change(patch:Partial<Draft>){
    setUndo([...undo.slice(-49),draft]);
    setRedo([]);
    save({...draft,...patch});
  }
  function update(part:Partial<Edit>){
    seekTo(undefined);
    const next={...edits,[index]:{...value,...part}};
    if(part.text!==undefined && phrase){
      for(let i=phrase.first;i<=phrase.last;i++){
        next[i]={...cues[i],text:part.text};
      }
    }
    change({edits:next});
  }
  const body={edits:changed,expected_version:track.version,trim_start_cs:draft.start,trim_end_cs:draft.end,
    framing_mode:draft.frame==="manual"?"smart_crop":draft.frame,crop_center:draft.frame==="manual"?draft.center/100:null,
    normalize_audio:draft.normalize};
  const render=useMutation({
    mutationFn:()=>apiRequest<{clip_id:string;version:number;quality_status:string}>("/clips/"+clip.clip_id+"/captions",{
      method:"PUT",body:JSON.stringify(body)}),
    onMutate:()=>busy(true),onSettled:()=>busy(false),
    onSuccess:async(result)=>{
      if(result.quality_status!=="failed")saveLocal(key,null);
      await Promise.all(["clips","clip-library","ops-health","profiles","caption-track"].map(k=>cache.invalidateQueries({queryKey:[k]})));
    },
    retry:false,
  });
  const at=position ?? Math.min(draft.end-1,Math.max(draft.start,value?.start_cs ?? 0));
  const cues=track.events.map((cue,i)=>edits[i]??original(cue));
  const phrases=captionGroups(cues);
  const phrase=phrases.find(g=>g.first<=index && index<=g.last);
  const fast=phrases.filter(g=>g.fast).map(g=>g.first);
  const silent=track.quiet ?? [];
  const leading=silent.find(g=>g.start===0);
  const trailing=silent.find(g=>g.end>=end-8);
  const suggestedIn=leading?Math.max(0,leading.end-15):0;
  const suggestedOut=trailing?Math.min(end,trailing.start+15):end;
  function center(cs:number,scale=zoom){
    const view=scroller.current;
    if(view)view.scrollLeft=view.clientWidth*(scale*cs/end-.5);
  }
  function jump(cs:number,play=true){
    const v=player.current;
    if(!v || !Number.isFinite(cs))return;
    setPlayTrim(false);
    v.pause();v.currentTime=cs/100;seekTo(cs);
    if(play){show(false);void v.play().catch(()=>{})}
  }
  function seek(i:number) {
    setIndex(i);saveLocal(key+":cue",i);
    const start=cues[i].start_cs;
    jump(start);center(start);
  }
  function reviewPoint(cs:number){
    const i=cues.findIndex(c=>c.start_cs<=cs && cs<c.end_cs);
    if(i>=0){setIndex(i);saveLocal(key+":cue",i)}
    center(cs);jump(cs);
  }
  function resize(scale:number){
    zoomTo(scale);requestAnimationFrame(()=>center(at,scale));
  }
  return <div className="studio-layout" tabIndex={0} onKeyDown={event=>{
    if(render.isPending || event.altKey || event.metaKey || event.ctrlKey ||
      (event.target as HTMLElement).closest("input,textarea,select,video,[contenteditable]"))return;
    if(event.key==="ArrowLeft" || event.key==="ArrowRight"){
      event.preventDefault();
      const next=index+(event.key==="ArrowLeft"?-1:1);
      if(cues[next])seek(next);
    }
    if(event.key.toLowerCase()==="k" && player.current){
      event.preventDefault();show(false);
      if(player.current.paused)void player.current.play().catch(()=>{});else player.current.pause();
    }
  }}>
    <div className="studio-monitor">
      <video ref={player} src={getPreviewUrl(clip)} poster={posterUrl(clip)} controls playsInline preload="metadata"
        aria-label="Edit preview" className="h-full w-full object-contain" hidden={showFrame && !invalid}
        onLoadedMetadata={e=>{e.currentTarget.currentTime=at/100}}
        onSeeked={e=>{if(e.currentTarget.paused && !showFrame)seekTo(Math.min(end,Math.round(e.currentTarget.currentTime*100)))}}
        onTimeUpdate={e=>{
          const v=e.currentTarget;
          if(showFrame || v.paused)return;
          const cs=Math.round(v.currentTime*100);
          if(playTrim && cs>=draft.end){v.pause();v.currentTime=draft.end/100;seekTo(draft.end);setPlayTrim(false);return}
          seekTo(Math.min(end,cs));
        }}/>
      {showFrame && !invalid && <DraftFrame id={clip.clip_id} body={JSON.stringify({...body,preview_cs:at})}/>}
    </div>
    <form className="studio-panel space-y-4" onSubmit={e=>{
      e.preventDefault();
      if(window.confirm("Render this as a separate version for fresh review?"))render.mutate();
    }}>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <label className="text-sm text-indigo-200"><input type="checkbox" checked={showFrame} onChange={e=>{player.current?.pause();show(e.target.checked)}}/> Show draft frame</label>
      <span className="text-xs text-zinc-400">{showFrame && !invalid?"Edited still":"Original playback"} · {(at/100).toFixed(2)}s</span>
    </div>
    <fieldset disabled={render.isPending || (render.isSuccess && render.data.quality_status!=="failed")} className="min-w-0 space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <button type="button" className={button} disabled={!undo.length} onClick={()=>{setRedo([...redo,draft]);save(undo.at(-1)!);setUndo(undo.slice(0,-1))}}>Undo</button>
        <button type="button" className={button} disabled={!redo.length} onClick={()=>{setUndo([...undo,draft]);save(redo.at(-1)!);setRedo(redo.slice(0,-1))}}>Redo</button>
        <button type="button" className="text-zinc-300" onClick={()=>{if(window.confirm("Discard this draft?")){change(initial);saveLocal(key,null);seekTo(undefined)}}}>Reset draft</button>
        <span className={saved?"text-zinc-400":"text-amber-200"}>{saved?"Drafts save on this device":"Storage unavailable. Keep this clip open."}</span>
      </div>
      <div className="space-y-2 rounded-xl border border-white/10 bg-black/30 p-3">
        <div className="flex items-center justify-between gap-2 text-xs">
          <strong className="text-sm">Timeline</strong>
          <div className="flex items-center gap-2">
            <button type="button" aria-label="Zoom out" className={button} disabled={zoom===1} onClick={()=>resize(zoom/2)}><ZoomOut size={14}/></button>
            <span className="w-5 text-center">{zoom}×</span>
            <button type="button" aria-label="Zoom in" className={button} disabled={zoom===8} onClick={()=>resize(zoom*2)}><ZoomIn size={14}/></button>
          </div>
        </div>
        <div className="overflow-x-auto pb-1" ref={scroller}>
          <div className="relative space-y-1" style={{width:100*zoom+"%"}}>
            <div className="flex justify-between text-[10px] tabular-nums text-zinc-400">
              {Array.from({length:zoom*4+1},(_,i)=><span key={i}>{(end*i/(zoom*400)).toFixed(1)}s</span>)}
            </div>
            <div className="relative flex h-12 items-center overflow-hidden rounded-md bg-zinc-900">
              {track.waveform.map((v,i)=><span key={i} className={"min-h-px flex-1 "+(i*end/160>=draft.start && i*end/160<draft.end?"bg-teal-400":"bg-zinc-700")} style={{height:100*v+"%"}}/>)}
              <input type="range" aria-label="Source position" className="absolute inset-0 h-full w-full cursor-crosshair opacity-0 focus-visible:opacity-70" min={0} max={end} value={at}
                onChange={e=>jump(e.target.valueAsNumber,false)}/>
            </div>
            <div className="relative h-8 overflow-hidden rounded-md bg-zinc-950" aria-label="Caption timeline">
              {cues.map((v,i)=><button type="button" title={v.text} key={i} onClick={()=>seek(i)} aria-label={"Play cue "+(i+1)}
                style={{left:v.start_cs/end*100+"%",width:Math.max(.15,(v.end_cs-v.start_cs)/end*100)+"%"}}
                className={"absolute inset-y-0 border-r border-black "+(index===i?"z-10 bg-indigo-400":edits[i]?"bg-teal-700":"bg-zinc-600 hover:bg-zinc-400")}/>)}
            </div>
            <div className="pointer-events-none absolute inset-y-5 z-10 w-px bg-white" style={{left:100*at/end+"%"}}/>
            <div className="relative h-7">
              <div className="absolute inset-y-2 rounded bg-indigo-500/40" style={{left:100*draft.start/end+"%",width:100*(draft.end-draft.start)/end+"%"}}/>
              {(["start","end"] as const).map(k=><input key={k} className="studio-trim" type="range" aria-label={k==="start"?"Trim start":"Trim end"}
                min={0} max={end} value={draft[k]} disabled={end<100} onChange={e=>{
                  const t=e.target.valueAsNumber;
                  const cs=k==="start"?Math.min(t,draft.end-100):Math.max(draft.start+100,t);
                  change({[k]:cs});jump(cs,false)
                }}/>)}
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs tabular-nums text-zinc-300">Keep {((draft.end-draft.start)/100).toFixed(2)}s</span>
          <button type="button" className={button+" text-xs"} onClick={()=>{jump(draft.start);setPlayTrim(true)}}>Play selection</button>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <button type="button" className={button} disabled={at>draft.end-100} onClick={()=>change({start:at})}>Set in</button>
        <button type="button" className={button} disabled={at<draft.start+100} onClick={()=>change({end:at})}>Set out</button>
        <span>{(draft.start/100).toFixed(2)} – {(draft.end/100).toFixed(2)}s</span>
        <button type="button" onClick={()=>change({start:0,end})}>Full clip</button>
      </div>
      {silent.length>0 && <details className="space-y-2 rounded-lg border border-white/10 p-3 text-xs">
        <summary>Quiet sections · {silent.length}</summary>
        <p className="text-zinc-400">Listen before trimming. These sections have low audio levels for at least 0.6s.</p>
        {suggestedOut-suggestedIn>=100 && (leading || trailing) &&
          <button type="button" className={button} onClick={()=>{change({start:suggestedIn,end:suggestedOut});jump(suggestedIn,false)}}>Trim quiet edges</button>}
        <div className="flex max-h-28 flex-wrap gap-2 overflow-auto">{silent.map(g=>
          <button type="button" key={g.start} className={button} onClick={()=>reviewPoint(Math.max(0,g.start-20))}>{g.start/100} – {g.end/100}s</button>)}</div>
      </details>}
      {current && <>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-3">
          <strong>Captions · {index+1} / {cues.length}</strong>
          <div className="flex gap-2 text-xs">
            <button type="button" disabled={!index} className={button} onClick={()=>seek(index-1)}>Previous cue</button>
            <button type="button" disabled={index===cues.length-1} className={button} onClick={()=>seek(index+1)}>Next cue</button>
          </div>
        </div>
        <div className="flex gap-2">
          <select aria-label="Caption cue" className={field+" flex-1"} value={index} onChange={e=>seek(Number(e.target.value))}>
            {track.events.map((v,i)=><option key={i} value={i}>{i+1} · {(edits[i]?.text ?? v.text).slice(0,45)}</option>)}
          </select>
          <button type="button" className={button} onClick={()=>seek(index)}>Play</button>
        </div>
        <div className="grid grid-cols-2 gap-3">{(["start_cs","end_cs"] as const).map(k=>
          <label key={k} className="text-xs">{k==="start_cs"?"Start":"End"} (seconds)
            <input className={field+" mt-1 w-full text-sm"} type="number" required min="0" max={end/100} step=".01"
              value={Number.isFinite(value[k])?value[k]/100:""} onChange={e=>update({[k]:Math.round(e.target.valueAsNumber*100)})}/>
          </label>)}</div>
        {phrase && phrase.last>phrase.first && <p className="text-xs text-zinc-400">
          Text changes apply to highlights {phrase.first+1}–{phrase.last+1}. Timing applies to cue {index+1}.
        </p>}
        <textarea aria-label="Caption text" className={field+" w-full"} maxLength={300} required rows={2} value={value.text} onChange={e=>update({text:e.target.value})}/>
        {invalid ? <p role="alert" className="text-amber-300">Give each edited cue text and a valid range within the clip.</p> :
          phrase?.fast && <p className="text-amber-300">Fast caption · over 20 characters per second</p>}
        <div className="flex flex-wrap items-center gap-3 text-xs">
          {!!fast.length && <button type="button" className="text-amber-200" onClick={()=>seek(fast.find(i=>i>index)??fast[0])}>Next fast caption · {fast.length}</button>}
          {value.text.trim().replace(/\s+/g," ")!==value.text && <button type="button" onClick={()=>update({text:value.text.trim().replace(/\s+/g," ")})}>Clean spacing</button>}
          <button type="button" className="text-xs text-indigo-200" onClick={()=>{const copy={...edits};
            for(let i=phrase?.first??index;i<=(phrase?.last??index);i++)delete copy[i];
            change({edits:copy})}}>Reset phrase</button>
        </div>
        {track.uncertain_words==null?<p className="text-xs text-zinc-400">Word confidence unavailable for this transcript.</p>:
          <details className="space-y-2 text-xs">
            <summary>Source words below 65% confidence · {track.uncertain_words.length}</summary>
            <div className="flex max-h-32 flex-wrap gap-2 overflow-auto">
              {track.uncertain_words.map((w,i)=><button key={i} type="button" className={button} onClick={()=>reviewPoint(w.start)}>{w.text} · {Math.round(w.probability*100)}%</button>)}
            </div>
          </details>}
      </>}
      <label className="block border-t border-white/10 pt-3 font-medium">Framing
        <select className={field+" mt-1 block w-full"} name="frame" value={draft.frame} onChange={e=>change({frame:e.target.value})}>
          <option value="pad">Fit with bars</option><option value="blur_fill">Fit with blurred background</option>
          <option value="smart_crop">Follow speaker motion · blur if unavailable</option><option value="manual">Manual crop</option>
        </select>
      </label>
      {draft.frame==="manual" && <label className="block text-xs">Horizontal focus · {draft.center}%
        <input type="range" min="0" max="100" className="block w-full accent-indigo-400" value={draft.center} onChange={e=>change({center:e.target.valueAsNumber})}/></label>}
      <label className="block"><input type="checkbox" name="normalize" checked={draft.normalize} onChange={e=>change({normalize:e.target.checked})}/> Normalize audio</label>
      {changed.length>500 && <p role="alert">Render up to 500 edited cues per version.</p>}
      <button className="w-full rounded-lg bg-indigo-500 px-4 py-3 font-semibold text-white hover:bg-indigo-400 disabled:opacity-50" disabled={invalid || changed.length>500 || render.isPending}>{render.isPending?"Rendering locally…":"Render new version"}</button>
    </fieldset>
    {render.error && <p role="alert" className="text-red-300">{render.error.message}</p>}
    {render.data && (render.data.quality_status==="failed" ? <p role="alert">This version failed quality checks. The original is unchanged.</p> :
      <Link className="text-indigo-200 underline" href={"/reviews?clip="+render.data.clip_id}>Review version {render.data.version} →</Link>)}
    <Versions clip={clip} track={track}/>
    <p className="text-xs text-zinc-400">← → Select cue · K Play or pause · Esc Close</p>
  </form></div>;
}

export function ComparePlayers({clip,peer,close}:{clip:Clip;peer:{title:string;url:string};close:()=>void}) {
  const root=useRef<HTMLDivElement>(null);
  const [failed,setFailed]=useState(false);
  return <div ref={root} className="space-y-2">
    <div className="grid grid-cols-2 gap-2">
      {[{title:clip.title,url:getPreviewUrl(clip)},peer].map(({title,url},i)=>
        <div key={url} className="min-w-0"><video controls playsInline muted={i===1} preload="metadata"
          poster={i===0?posterUrl(clip):undefined} className="max-h-[40dvh] w-full rounded-xl bg-black" src={url}/>
          <p className="mt-1 line-clamp-2">{title}</p></div>)}
    </div>
    <div className="flex flex-wrap gap-2">
      <button className={button} onClick={()=>{
        (document.getElementById("player-"+clip.clip_id) as HTMLVideoElement|null)?.pause();
        setFailed(false);
        root.current?.querySelectorAll("video").forEach(v=>{v.currentTime=0;void v.play().catch(()=>setFailed(true))});
      }}>Play both from start</button>
      <button className={button} onClick={close}>Close comparison</button>
    </div>
    {failed && <p role="alert">Use the individual playback controls.</p>}
  </div>;
}

function randomOrder(){return Math.random()<.5}

type Trial = {hooks:string[];votes:{code:string;option:number}[];ended:boolean;applied?:string};
type Results = {editorial?:{cuts:{clip_id:string;title:string;views:number|null;retention:number|null;platform:string}[]}};

export function HookTest({clip}:{clip:Clip}) {
  const id=clip.clip_id;
  const key="clipflow:headlines:1:"+getActiveProfileSlug()+":"+id+":"+clip.version;
  const [trial,setTrial]=useState(()=>readLocal<Trial|null>(key,null));
  const [code,setCode]=useState("");
  const [saved,setSaved]=useState(true);
  const [flip,setFlip]=useState(()=>randomOrder());
  const cache=useQueryClient();
  function store(next:Trial){
    setTrial(next);setSaved(saveLocal(key,next));setCode("");setFlip(randomOrder());
  }
  const run=useMutation({mutationFn:()=>apiRequest<{hooks:string[]}>("/clips/"+id+"/hook-options",{method:"POST"}),
    onSuccess:({hooks})=>store({hooks,votes:[],ended:false}),retry:false});
  const apply=useMutation({mutationFn:(title:string)=>updateClipMetadata(id,{title}),retry:false,
    onSuccess:async(_,title)=>{
      if(trial)store({...trial,applied:title});
      await Promise.all(["clips","clip-details","clip-library","clip-library-stats","review-queue"].map(k=>cache.invalidateQueries({queryKey:[k]})));
    }});
  const metrics=useQuery({queryKey:["headline-results",id,trial?.applied],enabled:!!trial?.applied && trial.applied===clip.title,
    queryFn:({signal})=>apiRequest<Results>("/operations/analytics",{signal}),retry:false});
  const results=metrics.data?.editorial?.cuts.filter(c=>c.clip_id===id && c.title===trial?.applied);
  const normalized=code.trim().toLowerCase();
  const used=trial?.votes.some(v=>v.code===normalized);
  const busy=run.isPending || apply.isPending;
  return <div className="space-y-2 border-t border-white/10 pt-3">
    <button className="text-indigo-300" disabled={busy} onClick={()=>{
      if(!trial || window.confirm("Replace this browser’s headline test and votes?")){apply.reset();run.mutate()}
    }}>{run.isPending?"Drafting locally…":trial?"Start a new headline test":"Draft two headlines with local AI"}</button>
    {run.error && <p role="alert">{run.error.message}</p>}
    {!saved && <p role="alert">Browser storage unavailable. Keep this tab open.</p>}
    {trial && <>
      {!trial.ended && <>
        <p className="text-xs text-zinc-400">Check accuracy before voting. One vote per code in this browser. Use an alias. Codes are stored locally and identities are unverified.</p>
        <label className="block">Reviewer code<input autoComplete="off" maxLength={40} className={field+" mt-1 block w-full"} value={code} onChange={e=>setCode(e.target.value)}/></label>
        {used && <p role="status">This code has voted.</p>}
      </>}
      {(flip && !trial.ended?[1,0]:[0,1]).map(n=>{
        const title=trial.hooks[n];
        const count=trial.votes.filter(v=>v.option===n).length;
        const winner=count>trial.votes.length/2;
        return trial.ended?<div key={n} className="rounded-lg bg-white/5 p-3">
          <p>{title}</p><p className="text-xs text-zinc-400">{count} votes{winner?" · Preferred headline":""}</p>
          {winner && !trial.applied && clip.review_status==="pending_review" && clip.title!==title &&
            <button disabled={busy} className={button+" mt-2"} onClick={()=>{
              if(window.confirm("Replace this clip’s title with the preferred headline?"))apply.mutate(title);
            }}>Use as clip title</button>}
        </div>:<button key={n} disabled={!normalized || used || busy} className={button+" block w-full text-left"}
          onClick={()=>store({...trial,votes:[...trial.votes,{option:n,code:normalized}]})}>{title}</button>
      })}
      {trial.ended?<p className="text-xs text-zinc-400">Local preferences only. A tie leaves the title unchanged. Only pending clips can use the winning title here.</p>:
        <button className={button} disabled={!trial.votes.length || busy} onClick={()=>store({...trial,ended:true})}>Show results ({trial.votes.length})</button>}
      {apply.error && <p role="alert">{apply.error.message}</p>}
      {trial.applied && <p>Applied title · {trial.applied}</p>}
      {trial.applied===clip.title && trial.applied && <Link className="block text-indigo-200" href="/analytics">
        {results?.length?results.map((r,i)=><span key={i} className="block">{r.platform} · {r.views??"—"} views · {r.retention==null?"Retention unavailable":r.retention+"% retention"}</span>):"View clip results in Analytics →"}
        <span className="block text-xs">Clip performance cannot isolate the effect of this title.</span>
      </Link>}
    </>}
  </div>;
}
