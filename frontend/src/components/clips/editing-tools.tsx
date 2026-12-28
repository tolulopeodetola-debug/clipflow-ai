"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { type Clip, getPreviewUrl, posterUrl } from "./clip-api";

type Cue = {index:number; start:string; end:string; text:string};
type Track = {editable:boolean; version:number; events:Cue[]; candidate_start:number; candidate_end:number};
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
  return <details className="space-y-3 rounded-xl border border-white/10 p-3" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>Caption timeline and framing · v{clip.version}</summary>
    {track.error ? <p role="alert">{track.error.message}</p> : !track.data ? <p>Reading captions…</p> :
      !track.data.editable ? <p>This version is queued. Manage the handoff in Schedule first.</p> :
      <Timeline clip={clip} track={track.data}/>}
  </details>;
}

function Timeline({clip,track}:{clip:Clip;track:Track}) {
  const [edits,setEdits] = useState<Record<number,Edit>>({});
  const [index,setIndex] = useState(0);
  const cache = useQueryClient();
  const end = Math.round(100*(track.candidate_end-track.candidate_start));
  const current = track.events[index];
  const value = current && (edits[index] ?? original(current));
  const changed = Object.entries(edits).map(([i,v])=>({index:Number(i),...v}));
  const invalid = changed.some(v=>!v.text.trim() || v.start_cs<0 || v.end_cs>end || !(v.end_cs>v.start_cs));
  const render = useMutation({
    mutationFn:(options:FormData)=>apiRequest<{clip_id:string;version:number;quality_status:string}>("/clips/"+clip.clip_id+"/captions",{
      method:"PUT",body:JSON.stringify({edits:changed,expected_version:track.version,framing_mode:options.get("frame"),normalize_audio:options.has("normalize")})}),
    onSuccess:()=>Promise.all(["clips","clip-library","ops-health","profiles"].map(k=>cache.invalidateQueries({queryKey:[k]}))),
    retry:false,
  });
  function seek(i:number) {
    setIndex(i);
    const player = document.getElementById("player-"+clip.clip_id) as HTMLVideoElement|null;
    if (player) {
      player.currentTime = (edits[i] ?? original(track.events[i])).start_cs/100;
      void player.play().catch(()=>{});
    }
  }
  function update(part:Partial<Edit>) {
    setEdits({...edits,[index]:{...value,...part}});
  }
  return <form className="space-y-3" onSubmit={e=>{
    e.preventDefault();
    if (window.confirm("Render a new version for review? The original video and its decisions will be preserved.")) render.mutate(new FormData(e.currentTarget));
  }}>
    <p className="text-xs leading-5 text-zinc-400">Select a cue to play the original. Changes appear in a new version after rendering. Each version needs its own approval and score.</p>
    <fieldset disabled={render.isPending || render.isSuccess} className="min-w-0 space-y-3">
      {current && <>
        <div className="relative h-8 overflow-hidden rounded-md bg-zinc-950" aria-label="Caption timeline">
          {track.events.map((cue,i)=>{
            const v=edits[i] ?? original(cue);
            return <button type="button" title={v.text} key={i} onClick={()=>seek(i)} aria-label={"Play cue "+(i+1)}
              style={{left:v.start_cs/end*100+"%",width:Math.max(.3,(v.end_cs-v.start_cs)/end*100)+"%"}}
              className={"absolute inset-y-1 border-r border-black "+(index===i?"z-10 bg-indigo-400":edits[i]?"bg-teal-700":"bg-zinc-600 hover:bg-zinc-400")}/>;
          })}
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
        <textarea aria-label="Caption text" className={field+" w-full"} maxLength={300} required rows={2} value={value.text} onChange={e=>update({text:e.target.value})}/>
        {invalid ? <p role="alert" className="text-amber-300">Give each edited cue text and a valid range within the clip.</p> :
          value.text.length*100/(value.end_cs-value.start_cs)>20 && <p className="text-amber-300">Fast caption · over 20 characters per second</p>}
        <button type="button" className="text-xs text-indigo-200" onClick={()=>{const copy={...edits};delete copy[index];setEdits(copy)}}>Reset cue</button>
      </>}
      <label className="block">Framing
        <select className={field+" mt-1 block w-full"} name="frame" defaultValue="blur_fill">
          <option value="pad">Fit with bars</option><option value="blur_fill">Fit with blurred background</option>
          <option value="smart_crop">Follow face · blur if unavailable</option>
        </select>
      </label>
      <label className="block"><input type="checkbox" name="normalize"/> Normalize audio</label>
      {changed.length>500 && <p role="alert">Render up to 500 edited cues per version.</p>}
      <button className={button} disabled={invalid || changed.length>500 || render.isSuccess || render.isPending}>{render.isPending?"Rendering locally…":"Render new version"}</button>
    </fieldset>
    {render.error && <p role="alert" className="text-red-300">{render.error.message}</p>}
    {render.data && (render.data.quality_status==="failed" ? <p role="alert">This version failed quality checks. The original is unchanged.</p> :
      <Link className="text-indigo-200 underline" href={"/reviews?clip="+render.data.clip_id}>Review version {render.data.version} →</Link>)}
  </form>;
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

export function HookTest({id}:{id:string}) {
  const [votes,setVotes]=useState<number[]>([]);
  const [flip,setFlip]=useState(false);
  const [end,setEnd]=useState(false);
  const run=useMutation({mutationFn:()=>apiRequest<{hooks:string[]}>("/clips/"+id+"/hook-options",{method:"POST"}),
    onSuccess:()=>{setVotes([]);setFlip(Math.random()<.5);setEnd(false)}, retry:false});
  return <div className="space-y-2 border-t border-white/10 pt-3">
    <button className="text-indigo-300" disabled={run.isPending} onClick={()=>run.mutate()}>
      {run.isPending?"Drafting locally…":run.data?"Start a new headline test":"Draft two headlines with local AI"}</button>
    {run.error && <p role="alert">{run.error.message}</p>}
    {run.data && <>
      <p className="text-xs text-zinc-400">Check accuracy first. Ask each reviewer to pick once. Order is randomized and results stay hidden until you finish. Leaving this clip clears the test.</p>
      {(flip && !end?[1,0]:[0,1]).map(n=><button key={n} disabled={end} className={button+" block w-full text-left"}
        onClick={()=>{setVotes([...votes,n]);setFlip(Math.random()<.5)}}>
        {run.data.hooks[n]} {end && " · "+votes.filter(v=>v===n).length+" votes"}</button>)}
      {end?<p>Local preferences only. Headlines and media are unchanged.</p>:
        <button className={button} disabled={!votes.length} onClick={()=>setEnd(true)}>Show results ({votes.length})</button>}
    </>}
  </div>;
}
