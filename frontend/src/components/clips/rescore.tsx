"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import type { Clip } from "./clip-api";

export function Rescore({clip}: {clip: Clip}) {
  const cache = useQueryClient();
  const run = useMutation({
    mutationKey: ["rescore", clip.clip_id],
    mutationFn: () => apiRequest("/clips/" + clip.clip_id + "/rescore", {method: "POST"}),
    onSettled: () => Promise.all(["clip-library","clips","clip-details","clip-readiness","approved-clips-for-handoff"]
      .map(key => cache.invalidateQueries({queryKey:[key]}))),
    retry: false,
  });
  if (!clip.handoff_blockers?.includes("final_score_missing") || clip.handoff_blockers.includes("media_unavailable")) return null;
  return <div className="mt-2">
    <button type="button" disabled={run.isPending} onClick={() => {
      if (window.confirm("Generate the missing final assessment with installed Ollama? The video and review decision will stay unchanged.")) run.mutate();
    }} className="rounded-lg border border-indigo-400/40 bg-indigo-500/10 px-3 py-2 font-medium text-indigo-200 disabled:opacity-60">
      {run.isPending ? "Scoring locally…" : "Rescore clip"}
    </button>
    {run.error && <p role="alert" className="mt-2 text-red-300">{run.error.message}</p>}
  </div>;
}
