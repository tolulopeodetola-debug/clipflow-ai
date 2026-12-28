"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { apiRequest } from "@/lib/api/client";
import { useVideos } from "@/hooks/use-dashboard";
import { formatBytes, formatStatus } from "@/utils/format";

type CleanupEvent = {
  id: string;
  executed_at: string;
  dry_run: boolean;
  artifact_type: string;
  relative_path: string;
  file_size_bytes: number;
  status: string;
  reason: string;
};

type CleanupPlan = {
  as_of: string;
  dry_run: boolean;
  eligible_count: number;
  reclaimable_bytes: number;
  items: { artifact_type: string; relative_path: string; file_size_bytes: number; reason: string }[];
};

type Inventory = {
  pinned_video_ids: string[];
  version: number;
  idle_hours: number;
  automatic_cleanup?: boolean;
  cleanup_frequency?: string;
  deletable_files: number;
  reclaimable_bytes?: number;
  source_bytes: number;
  clip_bytes: number;
  protected_jobs: number;
  manual_plans: number;
  protection: { video_id: string; original_retention_until: string; reasons: string[] }[];
  retention_days: Record<string, number>;
  recent_cleanup_events?: CleanupEvent[];
  blockers: string[];
};

export default function Settings() {
  const client = useQueryClient();
  const videos = useVideos();
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body: object }) =>
      apiRequest("/operations/" + path, { method: "PUT", body: JSON.stringify(body) }),
    onSettled: async () => {
      await Promise.all(["inventory", "refill"].map(key => client.invalidateQueries({ queryKey: [key] })));
    },
  });
  const planCleanup = useMutation({
    mutationFn: () => apiRequest<CleanupPlan>("/operations/cleanup/plan", { method: "POST" }),
  });
  const { data, error, refetch, isFetching } = useQuery({
    queryKey: ["inventory"],
    queryFn: ({ signal }) => apiRequest<Inventory>("/operations/inventory", { signal }),
  });
  return <div className="space-y-6">
    <h1 className="text-3xl font-bold">Settings</h1>
    <nav className="flex flex-wrap gap-5 text-indigo-300">
      <Link href="/autopilot">Automation policy →</Link><Link href="/accounts">Destination profiles →</Link>
    </nav>
    <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold">Storage inventory</h2>
        <div className="flex flex-wrap gap-2">
          <button
            disabled={planCleanup.isPending}
            className="rounded-lg border border-zinc-700 px-3 py-2 text-sm hover:bg-zinc-800 disabled:opacity-40"
            onClick={() => planCleanup.mutate()}
          >
            {planCleanup.isPending ? "Planning…" : "Preview cleanup (dry run)"}
          </button>
          <button
            disabled={isFetching}
            className="rounded-lg border border-zinc-700 px-3 py-2 text-sm hover:bg-zinc-800 disabled:opacity-40"
            onClick={() => refetch()}
          >
            {isFetching ? "Checking…" : "Refresh inventory"}
          </button>
        </div>
      </div>
      {planCleanup.error && <p role="alert" className="text-sm text-red-300">{planCleanup.error.message}</p>}
      {planCleanup.data && (
        <div role="status" className="space-y-2 rounded-lg border border-zinc-700 bg-zinc-950 p-4 text-sm">
          <p className="font-medium">
            Dry-run cleanup plan · {planCleanup.data.eligible_count} eligible file(s) · {formatBytes(planCleanup.data.reclaimable_bytes)} reclaimable
          </p>
          {!planCleanup.data.items.length ? (
            <p className="text-xs text-zinc-400">All local media is currently protected by retention, pin, review, or verification rules. Nothing would be deleted.</p>
          ) : (
            <ul className="space-y-1 text-xs text-zinc-300">
              {planCleanup.data.items.map(item => (
                <li key={item.relative_path}>
                  {formatStatus(item.artifact_type)} · {item.relative_path} ({formatBytes(item.file_size_bytes)}) — {item.reason}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {error ? <p role="alert">{error.message}</p> : data && <>
        <p className="text-sm text-zinc-400">Recorded sizes exclude intermediate files and backups. Cleanup frequency: {data.cleanup_frequency ?? "daily"}.</p>
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{Object.entries({
          "Originals": formatBytes(data.source_bytes),
          "Clips": formatBytes(data.clip_bytes),
          "Protected jobs": data.protected_jobs,
          "Outstanding export plans": data.manual_plans,
        }).map(([label, value]) => <div key={label} className="rounded-lg bg-zinc-950 p-4">
          <dt className="text-sm text-zinc-400">{label}</dt><dd className="mt-1 font-semibold">{value}</dd>
        </div>)}</dl>
        <h3 className="font-medium">Retention and replenishment</h3>
        <p className="text-sm text-zinc-400">The app records a local activity timestamp up to once per minute during interaction. It does not store keystrokes. Background refreshes do not restart the idle window.</p>
        <form key={data.version} className="grid gap-4 sm:grid-cols-2" onSubmit={event => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          change.mutate({
            path: "settings",
            body: {
              version: data.version,
              idle_hours: Number(fields.get("idle_hours")),
              original_days: Number(fields.get("original_days")),
              clip_days: Number(fields.get("clip_days")),
              audio_days: Number(fields.get("audio_days")),
              automatic_cleanup: fields.get("automatic_cleanup") === "on",
            },
          });
        }}>
          {[
            { label: "Original video days", name: "original_days", value: data.retention_days.originals },
            { label: "Published clip days", name: "clip_days", value: data.retention_days.published_clips },
            { label: "Intermediate audio days", name: "audio_days", value: data.retention_days.intermediate_audio },
            { label: "Idle hours before refill (24–36)", name: "idle_hours", value: data.idle_hours },
          ].map(item => <label key={item.name} className="text-sm">{item.label}
            <input className="mt-1 w-full rounded-lg border border-zinc-700 bg-zinc-950 p-2" type="number"
              required step={1} min={item.name === "idle_hours" ? 24 : 1} max={item.name === "idle_hours" ? 36 : 36500}
              name={item.name} defaultValue={item.value} />
          </label>)}
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input type="checkbox" name="automatic_cleanup" defaultChecked={data.automatic_cleanup ?? true} className="h-4 w-4 accent-indigo-500" />
            <span>Enable daily automatic cleanup policy (worker requires explicit --execute-cleanup; tombstones always preserved)</span>
          </label>
          <button disabled={change.isPending} className="rounded-lg bg-indigo-600 px-4 py-2 text-sm disabled:opacity-50">Save preferences</button>
        </form>
        {change.error && <p role="alert" className="text-red-300">{change.error.message}</p>}
        {change.isSuccess && <p role="status" className="text-emerald-300">Changes saved locally.</p>}
        <h3 className="font-medium">Pinned sources · {data.pinned_video_ids.length}</h3>
        <p className="text-sm text-zinc-400">A pin marks a source and its derived media for preservation. Unpinning does not remove files.</p>
        {videos.error && <p role="alert">{videos.error.message}</p>}
        {videos.data?.videos.map(video => {
          const pinned = data.pinned_video_ids.includes(video.video_id);
          const protection = data.protection?.find(row => row.video_id === video.video_id);
          return <div key={video.video_id} className="flex items-center justify-between gap-3 text-sm">
            <div className="min-w-0"><span className="break-all">{video.original_filename}</span>
              {protection && <p className="mt-1 text-xs text-zinc-400">
                Original retention threshold {new Date(protection.original_retention_until).toLocaleDateString()} · Protected · {protection.reasons.map(formatStatus).join(" · ")}
              </p>}
            </div>
            <button disabled={change.isPending} aria-pressed={pinned}
              className="shrink-0 rounded-lg border border-zinc-700 px-3 py-2 hover:bg-zinc-800"
              onClick={() => change.mutate({ path: "videos/" + video.video_id + "/pin", body: { pinned: !pinned } })}>
              {pinned ? "Unpin" : "Pin source"}
            </button>
          </div>;
        })}
        {data.recent_cleanup_events && data.recent_cleanup_events.length > 0 && (
          <div className="space-y-2 pt-2">
            <h3 className="font-medium">Recent cleanup tombstones</h3>
            <div className="divide-y divide-zinc-800 text-xs">
              {data.recent_cleanup_events.map(ev => (
                <div key={ev.id} className="flex flex-wrap justify-between gap-2 py-2 text-zinc-300">
                  <span>{formatStatus(ev.artifact_type)} · {ev.relative_path} · {formatStatus(ev.status)}</span>
                  <span className="text-zinc-500">{new Date(ev.executed_at).toLocaleString()}</span>
                </div>
              ))}
            </div>
          </div>
        )}
        <p className="text-sm text-amber-300">Inventory only · No automatic deletion active · {data.blockers.map(formatStatus).join(" · ")}</p>
      </>}
    </section>
  </div>;
}
