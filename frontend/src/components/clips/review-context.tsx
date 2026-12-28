"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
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
  const copies = clip.copies ?? [];
  return <div className="space-y-3 text-sm">
    {clip.hook && <div className="border-l-2 border-indigo-400 pl-3 text-zinc-300">
      <p className="mb-1 text-xs text-indigo-300">Opening hook · Moment estimate {clip.engagement_score}/100</p>
      {clip.hook}
    </div>}
    {!!clip.handoff_blockers?.length && <div className="rounded-xl border border-amber-400/20 bg-amber-400/5 p-3 text-xs text-amber-200">
      <p className="mb-1 font-semibold">Scheduling blocked</p>
      {clip.handoff_blockers.map(item => <p key={item}>{handoffMessage(item)}</p>)}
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
    <button className="text-xs font-medium text-indigo-300" onClick={() => void comparison.refetch()} disabled={comparison.isFetching}>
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
      {peer && <div><video key={peer.clip_id} className="max-h-[40vh] w-full rounded-xl bg-black" controls playsInline
        src={profileUrl(CLIP_API + "/clips/" + peer.clip_id + "/preview")}/>
        <button className="mt-1" onClick={()=>setPeer(undefined)}>Close comparison</button></div>}
    </div>}
  </div>;
}
