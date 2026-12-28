"use client";

import { useState } from "react";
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

type AutoSourcingConfig = {
  enabled: boolean;
  inactivity_days: number;
  max_videos_per_run: number;
  auto_approve_youtube_download: boolean;
  auto_queue_clipping: boolean;
  auto_record_rights: boolean;
  target_platforms: string[];
  updated_at: string | null;
};

type DiscoveredVideo = {
  video_id: string;
  url: string;
  title: string;
  creator: string;
  channel_id: string | null;
  niche: string | null;
  published_at: string | null;
  discovery_source: string;
};

type AutoSourcingRun = {
  id: string;
  triggered_at: string;
  dry_run: boolean;
  forced: boolean;
  status: string;
  inactivity_days: number;
  elapsed_hours: number | null;
  discovered_videos: DiscoveredVideo[];
  acquired_video_ids: string[];
  queued_job_ids: string[];
  rationale: string;
};

type AutoSourcingStatus = {
  config: AutoSourcingConfig;
  activity: {
    last_manual_source_at: string | null;
    inactivity_days: number;
    required_hours: number;
    elapsed_hours: number | null;
    eligible_after: string | null;
    elapsed: boolean;
  };
  ready: boolean;
  blockers: string[];
  seed_creators: {
    creator: string | null;
    channel_id: string | null;
    niche: string | null;
    sample_youtube_ids: string[];
    source_count: number;
  }[];
  discovered_videos: DiscoveredVideo[];
  runs: AutoSourcingRun[];
};

function AutoSourcingPanel() {
  const client = useQueryClient();
  const [lastPreview, setLastPreview] = useState<DiscoveredVideo[]>([]);
  const query = useQuery({
    queryKey: ["auto-sourcing"],
    refetchInterval: 30000,
    queryFn: ({ signal }) => apiRequest<AutoSourcingStatus>("/sources/auto-sourcing", { signal }),
  });

  const saveConfig = useMutation({
    mutationFn: (body: Partial<AutoSourcingConfig>) =>
      apiRequest<AutoSourcingConfig>("/sources/auto-sourcing", {
        method: "PUT",
        body: JSON.stringify(body),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["auto-sourcing"] }),
  });

  const runAction = useMutation({
    mutationFn: (payload: { dry_run: boolean; force_run: boolean }) =>
      apiRequest<{ run: AutoSourcingRun; discovered_videos: DiscoveredVideo[] }>("/sources/auto-sourcing/run", {
        method: "POST",
        body: JSON.stringify(payload),
      }),
    onSuccess: (res) => {
      setLastPreview(res.discovered_videos ?? []);
      void Promise.all(
        ["auto-sourcing", "registry", "videos", "jobs"].map((k) =>
          client.invalidateQueries({ queryKey: [k] })
        )
      );
    },
  });

  const data = query.data;
  const cfg = data?.config;

  return (
    <section className="space-y-4 rounded-xl border border-indigo-500/30 bg-zinc-900 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold">Inactivity Auto-Sourcing (YouTube Creator Discovery)</h2>
          <p className="mt-1 text-xs text-zinc-400">
            If no links are pasted, imported from Excel, or uploaded for the configured number of days (default 3 days), ClipFlow automatically searches YouTube for fresh videos from previously registered creators/channels, retrieves them, and queues clipping.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={runAction.isPending || !data}
            className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs hover:bg-zinc-800 disabled:opacity-40"
            onClick={() => runAction.mutate({ dry_run: true, force_run: true })}
          >
            {runAction.isPending ? "Searching YouTube…" : "Preview related YouTube videos"}
          </button>
          <button
            type="button"
            disabled={runAction.isPending || !data || !data.seed_creators.length}
            className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium hover:bg-indigo-500 disabled:opacity-40"
            onClick={() => {
              if (window.confirm("Simulate inactivity expiry now? This will discover related YouTube videos from registered creators, retrieve them, and queue clipping according to your settings below.")) {
                runAction.mutate({ dry_run: false, force_run: true });
              }
            }}
          >
            Test Now (Auto-Retrieve &amp; Clip)
          </button>
        </div>
      </div>

      {query.error && <p role="alert" className="text-sm text-red-300">{query.error.message}</p>}
      {saveConfig.error && <p role="alert" className="text-sm text-red-300">{saveConfig.error.message}</p>}
      {runAction.error && <p role="alert" className="text-sm text-red-300">{runAction.error.message}</p>}
      {saveConfig.isSuccess && <p role="status" className="text-xs text-emerald-300">Auto-sourcing settings saved.</p>}
      {runAction.data && (
        <p role="status" className="rounded-lg border border-emerald-500/30 bg-emerald-950/30 p-2.5 text-xs text-emerald-200">
          <strong>{formatStatus(runAction.data.run.status)}</strong> · {runAction.data.run.rationale}
          {runAction.data.run.queued_job_ids.length > 0 && (
            <> · <Link href="/processing" className="underline">View processing queue →</Link></>
          )}
        </p>
      )}

      {data && cfg && (
        <>
          <div className="grid gap-3 rounded-lg border border-zinc-800 bg-zinc-950 p-3 text-xs md:grid-cols-3">
            <div>
              <p className="text-zinc-500">Inactivity timer</p>
              <p className="mt-1 font-medium text-zinc-100">
                {data.activity.elapsed_hours !== null
                  ? `${data.activity.elapsed_hours}h / ${data.activity.required_hours}h (${data.activity.inactivity_days} days)`
                  : `No manual paste/upload yet (${data.activity.inactivity_days} days target)`}
              </p>
              <p className="mt-0.5 text-zinc-400">
                {data.activity.last_manual_source_at
                  ? `Last manual source: ${new Date(data.activity.last_manual_source_at).toLocaleString()}`
                  : "Paste or upload at least one YouTube link first."}
              </p>
            </div>
            <div>
              <p className="text-zinc-500">Registered seed creators / channels</p>
              <p className="mt-1 font-medium text-zinc-100">{data.seed_creators.length} creator seed(s)</p>
              <p className="mt-0.5 truncate text-zinc-400">
                {data.seed_creators.length
                  ? data.seed_creators.map(s => s.creator || s.sample_youtube_ids[0]).join(", ")
                  : "None registered yet"}
              </p>
            </div>
            <div>
              <p className="text-zinc-500">Status</p>
              <p className={`mt-1 font-medium ${data.ready ? "text-emerald-300" : "text-amber-300"}`}>
                {data.ready ? "Ready to auto-source" : data.blockers.map(formatStatus).join(" · ")}
              </p>
            </div>
          </div>

          <form
            key={cfg.updated_at ?? "default"}
            className="grid gap-3 rounded-lg border border-zinc-800 bg-zinc-950 p-4 text-xs"
            onSubmit={(e) => {
              e.preventDefault();
              const fd = new FormData(e.currentTarget);
              saveConfig.mutate({
                enabled: fd.has("enabled"),
                inactivity_days: Number(fd.get("inactivity_days") || 3),
                max_videos_per_run: Number(fd.get("max_videos_per_run") || 2),
                auto_approve_youtube_download: fd.has("auto_approve_youtube_download"),
                auto_queue_clipping: fd.has("auto_queue_clipping"),
              });
            }}
          >
            <div className="grid gap-3 md:grid-cols-2">
              <label className="block">
                Inactivity trigger duration (days, 1–30)
                <input
                  type="number"
                  name="inactivity_days"
                  min={1}
                  max={30}
                  defaultValue={cfg.inactivity_days}
                  className="mt-1 w-full rounded-lg border border-zinc-700 bg-zinc-900 p-2 text-sm"
                />
              </label>
              <label className="block">
                Max YouTube videos per auto-sourcing run (1–10)
                <input
                  type="number"
                  name="max_videos_per_run"
                  min={1}
                  max={10}
                  defaultValue={cfg.max_videos_per_run}
                  className="mt-1 w-full rounded-lg border border-zinc-700 bg-zinc-900 p-2 text-sm"
                />
              </label>
            </div>
            <div className="grid gap-2 md:grid-cols-2">
              <label className="flex items-center gap-2">
                <input type="checkbox" name="enabled" defaultChecked={cfg.enabled} />
                Enable automatic inactivity sourcing
              </label>
              <label className="flex items-center gap-2">
                <input type="checkbox" name="auto_approve_youtube_download" defaultChecked={cfg.auto_approve_youtube_download} />
                Allow direct YouTube video download
              </label>
              <label className="flex items-center gap-2">
                <input type="checkbox" name="auto_queue_clipping" defaultChecked={cfg.auto_queue_clipping} />
                Auto-queue retrieved videos for clipping
              </label>
              <p className="text-xs text-zinc-400">Record publishing rights separately for each source.</p>
            </div>
            <div>
              <button
                type="submit"
                disabled={saveConfig.isPending}
                className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs font-medium hover:bg-zinc-800 disabled:opacity-50"
              >
                {saveConfig.isPending ? "Saving…" : "Save auto-sourcing settings"}
              </button>
            </div>
          </form>

          {lastPreview.length > 0 && (
            <div className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">
                Discovered unseen videos from registered creators ({lastPreview.length})
              </h3>
              <div className="divide-y divide-zinc-800 rounded-lg border border-zinc-800 bg-zinc-950 text-xs">
                {lastPreview.map((v) => (
                  <div key={v.video_id} className="flex flex-wrap items-center justify-between gap-2 p-2.5">
                    <div className="min-w-0 flex-1">
                      <a href={v.url} target="_blank" rel="noreferrer" className="font-medium text-indigo-300 hover:underline">
                        {v.title}
                      </a>
                      <p className="text-zinc-400">
                        {v.creator}{v.niche ? ` · ${v.niche}` : ""} · {formatStatus(v.discovery_source)}
                      </p>
                    </div>
                    <span className="font-mono text-zinc-500">{v.video_id}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {data.runs.length > 0 && (
            <div className="space-y-1.5 pt-1">
              <h3 className="text-xs font-medium text-zinc-400">Recent auto-sourcing runs</h3>
              <div className="divide-y divide-zinc-800 text-xs">
                {data.runs.slice(0, 6).map((run) => (
                  <div key={run.id} className="flex flex-wrap justify-between gap-2 py-1.5">
                    <span className="text-zinc-200">
                      {formatStatus(run.status)}{run.dry_run ? " (dry run)" : ""}{run.forced ? " (manual test)" : ""} · {run.rationale}
                    </span>
                    <span className="text-zinc-500">{new Date(run.triggered_at).toLocaleString()}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}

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
    <p className="text-sm text-zinc-400">Search registered sources by creator and niche, configure inactivity-based YouTube auto-sourcing, and monitor replenishment.</p>
    <AutoSourcingPanel />
    <YouTubeSearch />
    <section className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
      <h2 className="font-semibold">Niche &amp; trend ranking</h2>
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
        <h2 id="refill" className="scroll-mt-24 font-semibold">Local upload replenishment</h2>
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
          <p className="text-sm text-amber-300">Automatic refill blocked · {data.blockers.map(reason=>reason==="owner_report_unverified"?"Manual publication awaiting independent verification":formatStatus(reason)).join(" · ")}
            {data.blockers.includes("owner_report_unverified") && <Link className="mt-2 block underline" href="/schedule#plans">Check the reported link and plan history. No automatic retry. →</Link>}</p>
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
