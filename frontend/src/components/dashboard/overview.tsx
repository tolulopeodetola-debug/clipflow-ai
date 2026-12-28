"use client";

import Link from "next/link";
import { ArrowRight, ChevronRight, RefreshCw, ShieldAlert, CalendarClock, CircleCheck, Activity, Play, ListRestart } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { useClipStats, useVideos, useJobs, useOperations } from "@/hooks/use-dashboard";
import { getPublishingReadyClips } from "@/components/clips/clip-delivery-api";
import { getClips, posterUrl } from "@/components/clips/clip-api";
import { formatDuration, formatBytes, formatStatus } from "@/utils/format";

const surface = "rounded-2xl border border-white/10 bg-[#141419]";
const action = "flex items-center gap-2 text-sm font-medium text-indigo-300 hover:text-indigo-100";

export function Overview() {
  const stats = useClipStats();
  const videos = useVideos();
  const jobs = useJobs();
  const ops = useOperations();
  const queue = useQuery({
    queryKey: ["clips", "review-preview"],
    queryFn: ({signal}) => getClips(new URLSearchParams({
      page_size: "4", sort_by: "highest_score", view: "review",
    }), signal),
    refetchInterval: 15000,
  });
  const exports = useQuery({
    queryKey: ["clips", "export-ready"],
    queryFn: ({signal}) => getPublishingReadyClips(1, 4, signal),
    refetchInterval: 30000, retry: false,
  });
  const ready = exports.isError ? undefined : exports.data;
  const client = useQueryClient();
  const ack = useMutation({
    mutationFn: (id: string) => apiRequest(`/operations/alerts/${id}/acknowledge`, {method: "POST"}),
    onSettled: () => client.invalidateQueries({queryKey: ["ops-health"]}),
  });
  const queries = [stats, videos, jobs, queue, ops, exports];
  const data = ops.isError ? undefined : ops.data;
  const clips = queue.data?.clips ?? [];
  const pending = queue.data?.total ?? data?.review_groups;
  const failed = jobs.data?.jobs.filter(job => ["failed","interrupted"].includes(job.status)).length;
  const counts = stats.data;
  const issues = [
    {count: data?.overdue_exports, title: "Past-due exports", detail: "Verify the outcome before retrying", icon: CalendarClock, href: "/schedule#plans"},
    {count: data?.permissions_to_verify, title: "Source permissions", detail: "Check missing or outdated evidence", icon: ShieldAlert, href: "/sources#permissions"},
    {count: failed, title: "Jobs to inspect", detail: "Check failures and interruptions", icon: ListRestart, href: "/processing"},
    {count: data?.worker_issues?.length, title: "Worker check-ins", detail: "Check local processes", icon: Activity, href: "/processing#workers"},
  ].filter(issue => !!issue.count);
  return <div className="space-y-7">
    <div className="flex items-center justify-between gap-3">
      <div><h1 className="text-3xl font-semibold">Studio overview</h1>
        <p className="mt-1.5 text-sm text-zinc-400">{data ? `${data.unique_media} unique videos · ${videos.data?.count ?? "…"} sources · ${data.duplicate_records} duplicates` : "Checking the active profile…"}</p>
      </div>
      <button aria-label="Refresh overview" type="button" onClick={() => queries.forEach(q => void q.refetch())} className="flex shrink-0 items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-zinc-400 hover:text-white">
        <RefreshCw size={14} className={queries.some(q=>q.isFetching) ? "animate-spin" : ""}/> <span className="hidden sm:inline">Refresh</span>
      </button>
    </div>
    {queries.some(q => q.isError) && <p role="alert" className="text-sm text-amber-300">Some workspace data is unavailable. Refresh before acting on these counts.</p>}
    <section aria-label="Production progress" className="grid grid-cols-2 gap-2 sm:grid-cols-4 sm:gap-3">
      {([
        ["Ready to export", ready?.total, ready?.total ? "#exports" : "/schedule"],
        ["To review", pending, "/reviews"],
        ["Approved", stats.isError ? undefined : counts?.review_status.approved, "/schedule"],
        ["Past due", data?.overdue_exports, "/schedule#plans"],
      ] as const).map(([title,count,href],i)=>
        <Link href={href} key={title} className={"rounded-2xl border p-3 transition sm:p-4 " + (i===0 ?
          "border-indigo-400/40 bg-indigo-500/12 hover:bg-indigo-500/20" : "border-white/10 bg-[#141419] hover:border-white/25")}>
          <div className="flex items-center justify-between text-sm text-zinc-300">{title}<ChevronRight size={15}/></div>
          <p className={"mt-1 text-3xl font-semibold tabular-nums "+(i===0 ? "text-indigo-200" : i===3 && count ? "text-amber-300" : "")}>{count ?? "—"}</p>
        </Link>)}
    </section>
    {ready && ready.total === 0 && !!counts?.review_status.approved &&
      <Link href="/schedule" className="-mt-4 block text-sm text-indigo-300">No approvals have cleared export checks. Resolve blockers →</Link>}
    {!!ready?.total && <section id="exports" className="scroll-mt-24 space-y-2">
      <h2 className="text-lg font-semibold">Ready for manual export</h2>
      {ready.clips.map(c=><Link className="block truncate text-sm text-indigo-200" key={c.clip_id} href={"/clips?clip="+c.clip_id}>{c.title} →</Link>)}
      {ready.total>4 && <Link className={action} href="/clips">Open library →</Link>}
    </section>}
    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_310px]">
      <section className="min-w-0">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 text-lg font-semibold">Review queue
            {pending != null && <span className="rounded-lg bg-indigo-400/15 px-2 py-0.5 text-sm text-indigo-200">{pending}</span>}
          </h2>
          <Link href="/reviews" className={action}>Open queue <ArrowRight size={16}/></Link>
        </div>
        {clips.length ? <div className="flex snap-x gap-3 overflow-x-auto pb-2 sm:grid sm:grid-cols-4">
          {clips.map((clip, index) => <Link href={`/reviews?clip=${clip.clip_id}`} key={clip.clip_id} className="group min-w-0 shrink-0 basis-[43%] snap-start">
            <div className="relative isolate aspect-[9/14] overflow-hidden rounded-xl border border-white/10 bg-zinc-900 transition group-hover:border-indigo-400">
              {clip.preview_url && <video aria-hidden muted playsInline preload="none" poster={posterUrl(clip)}
                className="absolute inset-0 size-full object-cover motion-safe:transition-transform motion-safe:group-hover:scale-105"/>}
              <div className="absolute inset-0 bg-linear-to-t from-black/90 via-transparent to-black/30"/>
              <span className="absolute top-3 left-3 rounded-md bg-black/70 px-2 py-1 text-xs font-medium text-white backdrop-blur">
                {clip.copies?.length ? (clip.copies.length+1)+" copies" : "0"+(index+1)}
              </span>
              <div className="absolute inset-x-3 bottom-3 flex items-center justify-between gap-1 text-xs font-medium">
                <span className="grid size-8 place-items-center rounded-full bg-white text-zinc-950 group-hover:bg-indigo-200"><Play size={14} fill="currentColor"/></span>
                {formatDuration(clip.duration_seconds)}
              </div>
            </div>
            <h3 className="mt-2.5 line-clamp-2 text-[15px] leading-5 font-semibold text-zinc-200 group-hover:text-indigo-200">{clip.title}</h3>
            <p className="mt-1 text-xs text-zinc-400">{clip.duplicate_occupied ? "Already approved elsewhere" : clip.rejected_copy ? "Previous rejection" : !clip.rights_confirmed ? "Check source rights" : "Rights verified"}</p>
          </Link>)}
        </div> : <div className={surface + " flex min-h-56 flex-col items-center justify-center gap-3 p-5 text-center"}>
          <CircleCheck className="text-indigo-300"/>
          <p>{queue.isError ? "Queue unavailable" : queue.isPending ? "Checking review queue…" : "Your review queue is clear"}</p>
          <Link className={action} href="/sources">Browse sources <ArrowRight size={15}/></Link>
        </div>}
      </section>
      <section className={surface + " px-5 py-4"}>
        <h2 className="mb-2 font-semibold">Needs attention</h2>
        {!issues.length && <p className="py-3 text-sm text-zinc-400">{!data ? "Waiting for status" : data.active_alerts.length ? "See alerts below" : "No outstanding issues"}</p>}
        {issues.map(({count, title, detail, icon: Icon, href}) => <Link key={title} href={href} className="group flex items-center gap-3 border-t border-white/8 py-4 first-of-type:border-0">
          <Icon size={18} className="shrink-0 text-amber-300"/>
          <div className="flex-1"><p className="text-sm font-medium group-hover:text-indigo-200">{title} · {count}</p><p className="mt-1 text-xs text-zinc-400">{detail}</p></div>
          <ChevronRight size={15} className="text-zinc-400"/>
        </Link>)}
        <Link href="/profiles" className={action + " border-t border-white/10 pt-4"}>All profiles <ArrowRight size={15}/></Link>
      </section>
    </div>
    {data?.active_alerts.map(alert => <div role="alert" key={alert.id} className={surface + " flex flex-wrap items-center justify-between gap-3 p-4 text-sm"}>
      <p>{formatStatus(alert.category)} · {alert.message}</p>
      <button className={action} disabled={ack.isPending} onClick={() => ack.mutate(alert.id)}>Acknowledge</button>
    </div>)}
    {ack.isError && <p role="alert">Could not acknowledge alert.</p>}
    <section id="workers" className="scroll-mt-24 space-y-3">
      <div className="flex items-center justify-between"><h2 className="text-lg font-semibold">Worker health</h2>
        <Link className={action} href="/processing#workers">Manage workers <ArrowRight size={16}/></Link></div>
      <div className="grid gap-2 sm:grid-cols-3 xl:grid-cols-5">
        {data?.workers.map(worker => <div key={worker.worker_name} className={surface + " p-4 text-sm"}>
          <p className="font-medium">{formatStatus(worker.worker_name)}</p>
          <p className={"mt-2 text-xs " + (worker.status === "healthy" ? "text-emerald-300" : "text-amber-300")}>{worker.status === "healthy" ? worker.mode === "preview" ? "Preview healthy" : worker.mode === "execution" ? "Execution active" : "Check-in only" : formatStatus(worker.status)}</p>
          <p className="mt-1 text-xs text-zinc-400">{worker.last_seen_at ? new Date(worker.last_seen_at).toLocaleString() : "No check-in yet"}</p>
          {worker.last_error && <p className="text-xs text-red-300">{worker.last_error}</p>}
        </div>)}
      </div>
      {!data && <p className="text-sm text-zinc-400">Worker status unavailable</p>}
      <p className="text-xs text-zinc-400">Workers run separately from the API and serve all profiles. A stale check-in means current activity is unknown.</p>
      <details className="space-y-2 text-xs text-zinc-400">
        <summary className="text-indigo-300">How to check workers</summary>
        <p>Check the existing processes and logs before restarting. Run this from backend/ to inspect two processing slots without claiming jobs.</p>
        <code className="block break-words rounded-lg bg-white/5 p-3 text-zinc-200">.venv/bin/python -m app.workers.processing_worker --dry-run --concurrency 2</code>
        <p>The supervisor runs Autopilot, delivery and lifecycle checks together. Leave execution flags off while investigating a missed check-in.</p>
      </details>
    </section>
    {!!data?.unverified_media && <p className="text-sm text-amber-200">{data.unverified_media} renders could not be verified and are excluded from the unique count.</p>}
    {counts && <footer className="flex flex-wrap gap-x-5 gap-y-2 text-xs text-zinc-400">
      <Link href="/clips">Quality checks · {counts.quality_status.passed} passed · {counts.quality_status.passed_with_warnings} warnings · {counts.quality_status.failed} failed</Link>
      <Link href="/settings">Clip storage · {formatBytes(counts.total_file_size_bytes)}</Link>
    </footer>}
  </div>;
}
