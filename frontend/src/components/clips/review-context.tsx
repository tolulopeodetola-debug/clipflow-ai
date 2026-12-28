"use client";

import { EditingTools, ComparePlayers, HookTest } from "./editing-tools";
import { Rescore } from "./rescore";
import Link from "next/link";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { profileUrl } from "@/lib/profile-store";
import { formatStatus, handoffMessage } from "@/utils/format";
import { CLIP_API, type Clip } from "./clip-api";

type Match = { clip_id: string; title: string; kind: "overlap" | "visual"; percent?: number };

export function ReviewContext({clip, choose}: {clip: Clip; choose: (id: string) => void}) {
  const [peer, setPeer] = useState<Match>();
  const comparison = useQuery({
    queryKey: ["comparison", clip.clip_id, clip.updated_at],
    queryFn: ({signal}) => apiRequest<{matches: Match[]; visual_checked: number; candidates: number}>(
      "/clips/" + clip.clip_id + "/comparison", {signal}),
    enabled: false, retry: false,
  });
  const [checks, setChecks] = useState(false);
  const diagnostics = useQuery({
    queryKey:["editorial-checks",clip.clip_id,clip.updated_at],
    queryFn:({signal})=>apiRequest<{captions:null|{opening:string; lines:number; fast:number; invalid:number};hook_score:number|null;overlap_profiles:number}>(
      "/clips/"+clip.clip_id+"/editorial-checks",{signal}),
    enabled:checks, retry:false,
  });
  const story=useMutation({
    mutationFn:()=>apiRequest<{completeness:number;context:string;emotional_arc:string;payoff:string;suggestion:string}>(
      "/clips/"+clip.clip_id+"/story-review",{method:"POST"}),retry:false,
  });
  const stories = useMutation({
    mutationFn:()=>apiRequest<{checked:number;matches:{clip_id:string;title:string}[]}>(
      "/clips/"+clip.clip_id+"/compare-stories",{method:"POST"}),
    retry:false,
  });
  const captions = diagnostics.data?.captions;
  const copies = clip.copies ?? [];
  return <div className="space-y-3 text-sm">
    {clip.preview_url && <EditingTools clip={clip}/>}
    {clip.hook && <div className="border-l-2 border-indigo-400 pl-3 text-zinc-300">
      <p className="mb-1 text-xs text-indigo-300">Opening hook · Moment estimate {clip.engagement_score}/100</p>
      {clip.hook}
    </div>}
    {!!clip.handoff_blockers?.length && <div className="rounded-xl border border-amber-400/20 bg-amber-400/5 p-3 text-sm leading-relaxed text-amber-200">
      <p className="mb-1 font-semibold">Scheduling blocked</p>
      {clip.handoff_blockers.map(item => <p key={item}>{handoffMessage(item)}</p>)}
      <Rescore clip={clip}/>
      {!clip.rights_confirmed && <Link className="mt-2 inline-block underline" href={`/sources#rights-${clip.video_id}`}>Review source rights →</Link>}
    </div>}
    {!!copies.length && <details className="space-y-2 rounded-xl border border-white/10 p-3 text-xs">
      <summary>{copies.length + 1} identical renders · Compare decisions</summary>
      {copies.map(copy => <div key={copy.clip_id} className="flex items-center justify-between gap-2 border-t border-white/10 pt-2">
        <span>{copy.title}<span className="mt-1 block text-zinc-400">{formatStatus(copy.review_status)}</span></span>
        {copy.review_status === "pending_review" ? <button className="text-indigo-300" onClick={()=>choose(copy.clip_id)}>Review</button> :
          <Link className="text-indigo-300" href={`/clips?clip=${copy.clip_id}`}>Inspect</Link>}
      </div>)}
    </details>}
    <details onToggle={e=>setChecks(e.currentTarget.open)} className="space-y-3 rounded-xl border border-white/10 p-3">
      <summary>Opening, captions and story similarity</summary>
      {diagnostics.isError ? <p role="alert">Unable to read editorial checks.</p> : !diagnostics.data ? <p>Reading captions…</p> :
        <div className="space-y-2 text-zinc-300">
          {!!diagnostics.data.overlap_profiles && <p className="text-amber-200">At least 80% of this source interval also appears in {diagnostics.data.overlap_profiles} other profile(s). Check for repetition.</p>}
          <p>Final hook score · {diagnostics.data.hook_score == null ? "Unavailable" : diagnostics.data.hook_score+"/100"}</p>
          {captions?.lines ? <>
            <p>First three seconds · {captions.opening || "No opening captions"}</p>
            <p>{captions.lines} phrases · {captions.fast} above 20 characters/sec · {captions.invalid} timing issues</p>
          </> : <p>Caption timing unavailable.</p>}
        </div>}
      <button className="block text-indigo-300" disabled={story.isPending} onClick={()=>story.mutate()}>
        {story.isPending?"Reading the story…":"Analyze story locally"}
      </button>
      {story.error && <p role="alert">{story.error.message}</p>}
      {story.data && <div className="space-y-2 rounded-lg bg-white/5 p-3 text-zinc-300">
        <p className="text-xs text-zinc-400">Caption analysis · Local AI estimate · Advisory only</p>
        <p>Story completeness · {story.data.completeness}/100</p>
        <p>Setup · {story.data.context}</p>
        <p>Emotional arc · {story.data.emotional_arc}</p>
        <p>Payoff · {story.data.payoff}</p>
        <p className="text-indigo-200">Suggested edit · {story.data.suggestion}</p>
      </div>}
      <button className="text-indigo-300" disabled={stories.isPending} onClick={()=>stories.mutate()}>
        {stories.isPending ? "Comparing story summaries…" : "Compare stories with local Ollama"}
      </button>
      {stories.isError && <p role="alert">{stories.error.message}</p>}
      {stories.data && <div className="space-y-2">
        <p className="text-zinc-400">{stories.data.matches.length} possible repeats among {stories.data.checked} recent cuts. Check the videos before deciding.</p>
        {stories.data.matches.map(m=><Link key={m.clip_id} className="block text-indigo-300" href={`/clips?clip=${m.clip_id}`}>{m.title} →</Link>)}
      </div>}
      <HookTest key={clip.clip_id} clip={clip}/>
    </details>
    <button className="text-sm font-medium text-indigo-300" onClick={() => void comparison.refetch()} disabled={comparison.isFetching}>
      {comparison.isFetching ? "Comparing cuts…" : "Find overlapping or visually similar cuts"}
    </button>
    {comparison.isError && <p role="alert">Comparison unavailable.</p>}
    {comparison.data && <div className="space-y-2 text-xs text-zinc-400">
      <p>{comparison.data.matches.length} {comparison.data.matches.length === 1 ? "suggestion" : "suggestions"} · {comparison.data.candidates
          ? `Compared frames for ${comparison.data.visual_checked} of ${comparison.data.candidates} similar-length cuts.`
          : "No other cuts of similar length to check."}</p>
      {comparison.data.matches.map(item => <button key={item.clip_id} className="block text-left text-indigo-200" onClick={()=>setPeer(item)}>
        {item.kind === "visual" ? "Visual match" : item.percent+"% overlap"} · {item.title} →
      </button>)}
      {peer && <ComparePlayers clip={clip} peer={{title:peer.title,url:profileUrl(CLIP_API+"/clips/"+peer.clip_id+"/preview")}} close={()=>setPeer(undefined)}/>}
    </div>}
  </div>;
}
