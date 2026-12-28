"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { formatStatus } from "@/utils/format";

type GroupSummary = {
  platform?: string;
  niche?: string;
  posts: number;
  views: number | null;
  likes: number | null;
  avg_retention_pct: number | null;
};

type SnapshotRow = {
  id: string;
  plan_id: string;
  platform: string;
  remote_id: string;
  niche: string | null;
  observed_at: string;
  views: number | null;
  likes: number | null;
  comments: number | null;
  shares: number | null;
  retention_pct: number | null;
  source: string;
};

type Metrics = {
  editorial: {
    cuts: {clip_id:string; platform:string; title:string; hook:string|null; score:number|null; duration:number; views:number|null; shares:number|null; retention:number|null; watch_seconds:number|null; source:string}[];
    duration_groups: {platform:string; band:string; measured:number; posts:number; retention:number|null}[];
    advice:string[];
    patterns?: {tag:string;count:number;hint:string;active:boolean}[];
    outlook?: {platform:string;band:string;estimate:number;error:number;tests:number;samples:number}[];
    judges?: {platform:string; model:string; persona_id:string; name:string; samples:number; correlation:number|null}[];
    panels?: {platform:string; samples:number; correlation:number|null}[];
  };
  delivery_states: Record<string, number>;
  awaiting_reconciliation: number;
  verified_posts: number | null;
  views: number | null;
  likes: number | null;
  comments: number | null;
  shares: number | null;
  retention: number | null;
  snapshot_count: number;
  measured_posts: number;
  by_platform: GroupSummary[];
  by_niche: GroupSummary[];
  recent_snapshots: SnapshotRow[];
  as_of: string;
  jobs: Record<string, number>;
  quality: Record<string, number>;
  new_segments_last_24h: number;
  repeat_renders_last_24h: number;
  unindexed_last_24h: number;
  median_wait_seconds: number | null;
  median_processing_seconds: number | null;
  wait_samples: number;
  processing_samples: number;
  reviews: Record<string, number>;
  reviewable_last_24h: number;
  handoffs: number;
  duplicate_sources: number;
};

type Calibration = {
  status: string;
  sample_posts: number;
  minimum_required: number;
  views_correlation: number | null;
  retention_correlation: number | null;
  tiers: {
    tier: string;
    posts: number;
    avg_predicted_score: number;
    avg_views: number | null;
    avg_retention_pct: number | null;
  }[];
  note: string;
};

const showMetric = (value: number | null | undefined, suffix = "") =>
  value === null || value === undefined ? "Unavailable" : `${value.toLocaleString()}${suffix}`;

export default function Analytics() {
  const { data, error, refetch } = useQuery({
    queryKey: ["metrics"],
    refetchInterval: 30000,
    queryFn: ({ signal }) => apiRequest<Metrics>("/operations/analytics", { signal }),
  });
  const calibration = useQuery({
    queryKey: ["calibration"],
    refetchInterval: 60000,
    queryFn: ({ signal }) => apiRequest<Calibration>("/operations/calibration", { signal }),
  });
  if (error) return <p role="alert">{error.message} <button onClick={() => refetch()}>Retry</button></p>;
  if (!data) return <p>Loading workspace metrics…</p>;
  const tips = [
    ...(data.editorial?.advice ?? []),
    ...(data.editorial?.patterns ?? []).filter(row=>row.active).map(row=>row.hint),
  ];
  const day = Math.floor(Date.parse(data.as_of) / 86400000);
  const focus = tips.length ? tips[day % tips.length] : null;
  const recent = (data.editorial?.cuts ?? []).filter(row=>row.retention!=null);
  const platforms = Array.from(new Set(recent.map(r=>r.platform)));
  return <div className="space-y-6">
    <h1 className="text-3xl font-bold">Analytics</h1>
    <p className="text-sm text-zinc-400">Workspace activity as of {new Date(data.as_of).toLocaleString()}. Counts include all recorded history unless specified.</p>
    <section className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-indigo-400/25 bg-indigo-400/8 p-5">
      <div className="max-w-2xl">
        <h2 className="font-semibold">Today’s editorial focus</h2>
        <p className="mt-1 text-sm text-indigo-100">{focus ?? (data.measured_posts ?
          "Keep the topic and audience similar while testing one change to the opening. Compare retention on the same platform." :
          "No measured posts yet. Review the first three seconds of a pending clip and note whether the opening makes sense on its own.")}</p>
      </div>
      <Link href="/reviews" className="text-sm font-medium text-indigo-200">Open review queue →</Link>
    </section>
    <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">Verified post performance</h2>
        <span className="text-xs text-zinc-400">
          {data.snapshot_count ?? 0} snapshots across {data.measured_posts ?? 0} verified posts
        </span>
      </div>
      {!data.measured_posts && <div className="space-y-2 rounded-lg border border-white/10 p-4 text-sm text-zinc-300">
        <h3 className="font-medium text-white">How to unlock performance insights</h3>
        <p>1. <Link href="/panel" className="text-indigo-200 underline">Run Test Crowd</Link> on the final render before submission.</p>
        <p>2. <Link href="/schedule#plans" className="text-indigo-200 underline">Review delivery in Schedule</Link> and reconcile the provider receipt. An owner report alone cannot verify a post.</p>
        <p>3. Record measured retention for that post. Five distinct matched videos on one platform are needed for a comparison.</p>
      </div>}
      {!!data.measured_posts && <dl className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        {Object.entries({
          "Total views": showMetric(data.views),
          "Total likes": showMetric(data.likes),
          "Total comments": showMetric(data.comments),
          "Total shares": showMetric(data.shares),
          "Average retention": showMetric(data.retention, "%"),
        }).map(([label, value]) => <div key={label} className="rounded-lg bg-zinc-950 p-3">
          <dt className="text-xs text-zinc-400">{label}</dt>
          <dd className="mt-1 text-lg font-semibold tabular-nums">{value}</dd>
        </div>)}
      </dl>}
      {(data.by_platform?.length > 0 || data.by_niche?.length > 0) && (
        <div className="grid gap-4 md:grid-cols-2">
          {data.by_platform?.length > 0 && <div className="space-y-2">
            <h3 className="text-sm font-medium text-zinc-300">By platform</h3>
            {data.by_platform.map(row => (
              <p key={row.platform} className="flex justify-between gap-2 text-sm text-zinc-300">
                <span>{row.platform} ({row.posts})</span>
                <span className="tabular-nums text-zinc-400">
                  Views {showMetric(row.views)} · Ret {showMetric(row.avg_retention_pct, "%")}
                </span>
              </p>
            ))}
          </div>}
          {data.by_niche?.length > 0 && <div className="space-y-2">
            <h3 className="text-sm font-medium text-zinc-300">By niche</h3>
            {data.by_niche.map(row => (
              <p key={row.niche} className="flex justify-between gap-2 text-sm text-zinc-300">
                <span>{row.niche} ({row.posts})</span>
                <span className="tabular-nums text-zinc-400">
                  Views {showMetric(row.views)} · Ret {showMetric(row.avg_retention_pct, "%")}
                </span>
              </p>
            ))}
          </div>}
        </div>
      )}
      {data.recent_snapshots?.length > 0 && (
        <div className="space-y-2 pt-2">
          <h3 className="text-sm font-medium text-zinc-300">Recent metric snapshots</h3>
          <div className="divide-y divide-zinc-800 text-xs">
            {data.recent_snapshots.map(s => (
              <div key={s.id} className="flex flex-wrap justify-between gap-2 py-2 text-zinc-300">
                <span>{s.platform} · {s.remote_id}{s.niche ? ` · ${s.niche}` : ""}</span>
                <span className="tabular-nums text-zinc-400">
                  {new Date(s.observed_at).toLocaleString()} · Views {showMetric(s.views)} · Likes {showMetric(s.likes)} · Ret {showMetric(s.retention_pct, "%")}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
    {data.editorial && <section className="space-y-4 rounded-2xl border border-white/10 bg-zinc-900 p-5">
      <h2 className="font-semibold">What holds attention?</h2>
      {!!data.editorial.patterns?.length && <div className="space-y-2 text-sm">
        <h3>Editorial signals · last 100 human decisions</h3>
        {data.editorial.patterns.map(p=><p className="text-zinc-300" key={p.tag}>{p.tag} · {p.count} rejections · {p.active?p.hint:"Needs three tagged clips to guide selection"}</p>)}
      </div>}
      {data.editorial.outlook?.length ? data.editorial.outlook.map(f=><div key={f.platform+f.band} className="text-sm">
        <p>{f.platform} · {f.band} · Estimated retention {f.estimate}% from {f.samples} clips</p>
        <p className="text-zinc-400">Average error {f.error} percentage points on {f.tests} later clips. Based on the historical average for this duration.</p>
      </div>):<p className="text-sm text-zinc-400">Retention forecasts need five measured clips and three later tests in the same platform and length group.</p>}
      {data.editorial.advice.length ? data.editorial.advice.map(line=><p className="text-sm text-indigo-200" key={line}>{line}</p>) :
        <p className="text-sm text-zinc-400">Compare lengths once two duration groups on the same platform each have at least three verified posts with retention data.</p>}
      {data.editorial.duration_groups.map(g=><p key={g.platform+g.band} className="text-sm">{g.platform} · {g.band} · {showMetric(g.retention,"%")} average retention · {g.measured} of {g.posts} measured</p>)}
      <div className="space-y-1 border-t border-white/10 pt-4 text-sm">
        <h3 className="font-semibold">Test Crowd scores and measured retention</h3>
        <p className="text-zinc-400">Only tests before submission with the same video fingerprint count. Correlation needs at least five distinct videos on the same platform and variation in both measures.</p>
        {data.editorial.panels?.length ? data.editorial.panels.map(item =>
          <p key={item.platform}>{item.platform} · {item.samples} pairs · Correlation {showMetric(item.correlation)}</p>) :
          <p className="text-zinc-400">No matching results yet.</p>}
        {!!data.editorial.judges?.length && <details className="space-y-2 pt-2">
          <summary>Compare individual reviewer roles</summary>
          <p className="text-xs text-zinc-400">Roles using the same model can share biases. Correlation describes this sample only. It does not change automatic decisions.</p>
          {data.editorial.judges.map(j=><div key={[j.platform,j.model,j.persona_id].join("/")} className="flex flex-wrap justify-between gap-2 border-t border-white/10 pt-2">
            <span>{j.name} · {j.platform} · {j.model}</span><span>{j.samples} videos · {j.samples<5?(5-j.samples)+" more needed":j.correlation==null?"Insufficient variation":"r = "+j.correlation}</span>
          </div>)}
        </details>}
      </div>
      {platforms.map(platform=>{
        const measured=recent.filter(row=>row.platform===platform);
        if(measured.length<3) return null;
        const top=measured.reduce((a,b)=>(a.retention??0)>=(b.retention??0)?a:b);
        return <div className="space-y-2 rounded-xl bg-zinc-950 p-4 text-sm" key={platform}>
          <h3 className="font-semibold">{platform} · Recent retention</h3>
          <div className="flex h-16 items-end gap-1">{measured.slice().reverse().map((row,i)=>
            <div key={i} className="min-h-px flex-1 rounded-t bg-indigo-400" style={{height:row.retention+"%"}}
              title={row.title+" · "+row.retention+"%"} aria-label={row.title+" · "+row.retention+"%"}/>)}</div>
          <p className="text-xs text-zinc-400">{measured.length} measurements · oldest to newest</p>
          <p>Highest retention in this sample · {top.retention}%</p>
          <Link className="block text-indigo-200" href={"/clips?clip="+top.clip_id}>{top.hook || top.title} →</Link>
        </div>;
      })}
      {data.editorial.cuts.map((row,i)=><details key={i} className="space-y-2 border-t border-white/10 pt-3 text-sm">
        <summary>{row.platform} · {row.title} · {showMetric(row.retention,"%")} retention</summary>
        <p>{row.hook ?? "Opening hook unavailable"}</p>
        <p className="text-zinc-400">{Math.round(row.duration)}s · Score {showMetric(row.score)} · Views {showMetric(row.views)} · Shares {showMetric(row.shares)} · Watch time {showMetric(row.watch_seconds,"s")} · {formatStatus(row.source)}</p>
      </details>)}
    </section>}
    <div className="grid gap-4 md:grid-cols-3">
      {Object.entries({
        "Reviewable clips · 24h": data.reviewable_last_24h,
        "Internal handoffs": data.handoffs,
        "Duplicate sources": data.duplicate_sources,
      }).map(([label, n]) =>
        <section key={label} className="rounded-xl border border-zinc-800 bg-zinc-900 p-5">
          <h2 className="text-sm text-zinc-400">{label}</h2><p className="mt-3 text-3xl font-semibold tabular-nums">{n}</p>
        </section>)}
    </div>
    <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
      <h2 className="font-semibold">Production over the last 24 hours</h2>
      <dl className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        {Object.entries({
          "New source segments": data.new_segments_last_24h,
          "Repeat renders": data.repeat_renders_last_24h,
          "Unindexed renders": data.unindexed_last_24h,
          ["Median queue wait · " + data.wait_samples + " jobs"]: data.median_wait_seconds === null ? "Unavailable" : data.median_wait_seconds + "s",
          ["Median processing · " + data.processing_samples + " jobs"]: data.median_processing_seconds === null ? "Unavailable" : data.median_processing_seconds + "s",
        }).map(([label, value]) => <div key={label}>
          <dt className="text-xs text-zinc-400">{label}</dt>
          <dd className="mt-1 text-lg font-semibold tabular-nums">{value}</dd>
        </div>)}
      </dl>
      <p className="text-xs leading-relaxed text-zinc-400">An exact match on file fingerprint and start and end times counts once across reviewable renders. Overlapping cuts can count separately. Queue wait excludes retried jobs. Processing time covers the last completed attempt.</p>
    </section>
    <div className="grid gap-4 lg:grid-cols-3">
      {Object.entries({ "Processing jobs": data.jobs, "Quality control": data.quality, "Review status": data.reviews }).map(([label, items]) => {
        const total = Object.values(items).reduce((sum, n) => sum + n, 0);
        return <section key={label} className="space-y-4 rounded-xl border border-zinc-800 p-5">
          <h2 className="font-semibold">{label}</h2>
          {!total && <p className="text-sm text-zinc-400">No records yet.</p>}
          {Object.entries(items).map(([key, n]) => <div key={key}>
            <p className="flex justify-between gap-2 text-sm"><span>{formatStatus(key)}</span><span>{n}</span></p>
            <progress aria-label={formatStatus(key)} className="h-2 w-full accent-indigo-500" max={total} value={n} />
          </div>)}
        </section>;
      })}
    </div>
    {calibration.data && (
      <section className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-semibold">How well did scores predict performance?</h2>
          <span className="text-xs text-zinc-400">
            {calibration.data.sample_posts} verified scored post(s) · {formatStatus(calibration.data.status)}
          </span>
        </div>
        {calibration.data.status === "calibrated" ? (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="rounded-lg bg-zinc-950 p-3 text-sm">
                <p className="text-xs text-zinc-400">Score ↔ Views correlation (r)</p>
                <p className="mt-1 text-lg font-semibold tabular-nums">{calibration.data.views_correlation ?? "Unavailable"}</p>
              </div>
              <div className="rounded-lg bg-zinc-950 p-3 text-sm">
                <p className="text-xs text-zinc-400">Score ↔ Retention correlation (r)</p>
                <p className="mt-1 text-lg font-semibold tabular-nums">{calibration.data.retention_correlation ?? "Unavailable"}</p>
              </div>
            </div>
            <div className="divide-y divide-zinc-800 text-xs">
              {calibration.data.tiers.map(t => (
                <div key={t.tier} className="flex flex-wrap justify-between gap-2 py-2">
                  <span className="text-zinc-200">{t.tier} · {t.posts} post(s) · avg score {t.avg_predicted_score}</span>
                  <span className="tabular-nums text-zinc-400">
                    Avg views {showMetric(t.avg_views)} · Avg retention {showMetric(t.avg_retention_pct, "%")}
                  </span>
                </div>
              ))}
            </div>
          </>
        ) : (
          <p className="text-xs text-zinc-400">{calibration.data.note}</p>
        )}
      </section>
    )}
    <section className="space-y-3 rounded-xl border border-zinc-800 p-5">
      <h2 className="font-semibold">Delivery status</h2>
      <p>Verified posts · {data.verified_posts ?? "Unavailable"}</p>
      <p>Awaiting reconciliation · {data.awaiting_reconciliation ?? "Unavailable"}</p>
      {Object.entries(data.delivery_states ?? {}).map(([state, n]) => <p key={state}>{formatStatus(state)} · {n}</p>)}
      <p className="text-sm text-zinc-400">Only the latest state of each plan is counted. A submission or internal handoff does not confirm publication. Views and retention require verified provider snapshots.</p>
    </section>
  </div>;
}
