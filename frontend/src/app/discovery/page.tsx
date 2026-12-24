"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { YouTubeSearch } from "@/components/sources/youtube-search";
import { Registry } from "@/components/sources/registry";
import { apiRequest } from "@/lib/api/client";
import { formatStatus } from "@/utils/format";

type RefillRun = {
  id: string;
  triggered_at: string;
  dry_run: boolean;
  status: string;
  idle_hours: number;
  selected_video_id: string | null;
  created_job_id: string | null;
  rationale: string;
};

type Refill = {
  ready?: boolean;
  activity: { idle_hours: number; last_activity: string | null; elapsed: boolean };
  blockers: string[];
  candidates: { video_id: string; name: string; creator?: string | null; niche?: string | null; reason: string }[];
  runs?: RefillRun[];
};

type NicheRow = {
  niche: string;
  registered_sources: number;
  active_trend_observations: number;
  verified_snapshots: number;
  avg_views: number | null;
  avg_retention_pct: number | null;
  evidence_status: string;
};

export default function Discovery() {
  const client = useQueryClient();
  const result = useQuery({
    queryKey: ["refill"],
    refetchInterval: 30000,
    queryFn: ({ signal }) => apiRequest<Refill>("/operations/refill", { signal }),
  });
  const niches = useQuery({
    queryKey: ["niche-ranking"],
    refetchInterval: 60000,
    queryFn: ({ signal }) => apiRequest<{ as_of: string; niches: NicheRow[] }>("/sources/niche-ranking", { signal }),
  });
  const trigger = useMutation({
    mutationFn: (dryRun: boolean) =>
      apiRequest<{ run: RefillRun; enqueued: number }>("/operations/refill/run", {
        method: "POST",
        body: JSON.stringify({ dry_run: dryRun }),
      }),
    onSettled: () => client.invalidateQueries({ queryKey: ["refill"] }),
  });

  const data = result.data;
  const blocked = !data || data.blockers.length > 0 || !data.candidates.length;

  return <div className="space-y-6">
    <h1 className="text-3xl font-bold">Discovery</h1>
    <p className="text-sm text-zinc-400">Search registered sources by creator and niche, inspect evidence-based niche ranking, and monitor idle-window replenishment.</p>
    <YouTubeSearch />
    <section className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
      <h2 className="font-semibold">Niche & trend ranking</h2>
      <p className="text-xs text-zinc-400">Ranked strictly from persisted verified post metrics, active trend observations, and registered sources. Missing metrics stay unavailable.</p>
      {niches.error ? <p role="alert" className="text-sm text-red-300">{niches.error.message}</p> :
        !niches.data?.niches.length ? <p className="text-sm text-zinc-400">No niches recorded yet. Tag sources with a niche on upload or spreadsheet import.</p> : (
          <div className="divide-y divide-zinc-800 text-sm">
            {niches.data.niches.map(row => (
              <div key={row.niche} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                <div>
                  <p className="font-medium text-zinc-100">{row.niche}</p>
                  <p className="text-xs text-zinc-400">
                    {row.registered_sources} source(s) · {row.active_trend_observations} active trend note(s) · {row.verified_snapshots} verified snapshot(s)
                  </p>
                </div>
                <div className="text-right text-xs text-zinc-300 tabular-nums">
                  <p>Avg views: {row.avg_views !== null ? row.avg_views.toLocaleString() : "Unavailable"}</p>
                  <p className="text-zinc-400">Avg retention: {row.avg_retention_pct !== null ? `${row.avg_retention_pct}%` : "Unavailable"} · {formatStatus(row.evidence_status)}</p>
                </div>
              </div>
            ))}
          </div>
        )}
    </section>
    <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold">Autonomous replenishment</h2>
        <div className="flex flex-wrap gap-2">
          <button
            disabled={trigger.isPending || !data}
            className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs hover:bg-zinc-800 disabled:opacity-40"
            onClick={() => trigger.mutate(true)}
          >
            {trigger.isPending ? "Checking…" : "Run dry-run check"}
          </button>
          <button
            disabled={trigger.isPending || blocked}
            className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium hover:bg-indigo-500 disabled:opacity-40"
            onClick={() => {
              if (window.confirm("Enqueue the top authorized local source for processing?")) {
                trigger.mutate(false);
              }
            }}
          >
            Enqueue top source
          </button>
        </div>
      </div>
      {trigger.error && <p role="alert" className="text-sm text-red-300">{trigger.error.message}</p>}
      {trigger.data && <p role="status" className="text-sm text-emerald-300">
        {trigger.data.run.dry_run ? "Dry run recorded" : "Replenishment executed"} · {formatStatus(trigger.data.run.status)} · {trigger.data.run.rationale}
      </p>}
      {result.error ? <p role="alert">{result.error.message}</p> : !data ? <p>Checking local uploads…</p> : <>
        {data.blockers.length > 0 ? (
          <p className="text-sm text-amber-300">Automatic refill blocked · {data.blockers.map(formatStatus).join(" · ")}</p>
        ) : (
          <p className="text-sm text-emerald-300">Idle conditions satisfied · {data.candidates.length} eligible source(s) ready.</p>
        )}
        <p className="text-sm text-zinc-400">
          Idle window · {data.activity.idle_hours} hours · {data.activity.elapsed ? "Elapsed" : "Waiting"}
          {data.activity.last_activity && " · Last interaction " + new Date(data.activity.last_activity).toLocaleString()}
        </p>
        <p className="text-sm text-zinc-400">Checks up to 100 recent unprocessed uploads, ranked by verified niche performance and deduplicated across history and cleanup tombstones.</p>
        {!data.candidates.length && <p className="text-sm text-zinc-300">No qualifying local sources found.</p>}
        <div className="space-y-2">
          {data.candidates.map(c => <article key={c.video_id} className="rounded-lg border border-zinc-800 bg-zinc-950 p-3 break-words">
            <p className="text-sm font-medium">{c.name}</p>
            <p className="mt-1 text-xs text-zinc-400">
              {c.niche ? `Niche: ${c.niche} · ` : ""}{c.creator ? `Creator: ${c.creator} · ` : ""}{c.reason}
            </p>
          </article>)}
        </div>
        {data.runs && data.runs.length > 0 && (
          <div className="space-y-2 pt-2">
            <h3 className="text-sm font-medium text-zinc-300">Recent replenishment runs</h3>
            <div className="divide-y divide-zinc-800 text-xs">
              {data.runs.map(run => (
                <div key={run.id} className="flex flex-wrap justify-between gap-2 py-2">
                  <span className="text-zinc-200">{formatStatus(run.status)}{run.dry_run ? " (dry run)" : ""} · {run.rationale}</span>
                  <span className="text-zinc-500">{new Date(run.triggered_at).toLocaleString()}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </>}
      <Link className="block text-sm text-indigo-300" href="/sources">Manage source permissions →</Link>
    </section>
    <Registry />
  </div>;
}
