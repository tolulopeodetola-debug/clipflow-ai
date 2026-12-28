"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { formatStatus } from "@/utils/format";

type Item = {
  id: string; title: string; state: string; review: string; held: boolean;
  deadline: string | null; hold_reason: string | null;
  retries: {action: string; outcome: string; failures: number; next: string | null}[];
};
type Dashboard = {
  policy: null | { version: number; updated_at: string; configuration: {
    enabled: boolean; automatic_approval_enabled: boolean; automatic_queue_handoff_enabled: boolean;
    human_review_required:boolean; adaptive_review_enabled:boolean;
    review: Record<string,number>;
  }};
  total: number; clips: Item[];
};
type Report = {
  eligibility: { blockers: string[]; warnings: string[] };
  handoff: { ready: boolean; checks: Record<string, boolean>; content_rights: { blockers: string[] } | null };
};
const button = "rounded-lg border border-zinc-700 px-3 py-2 text-sm hover:bg-zinc-800 disabled:opacity-50";
const localTime = (iso: string) => new Date(iso).toLocaleString();

function ClipControls({clip, configured}: {clip: Item; configured: boolean}) {
  const client = useQueryClient();
  const [show, setShow] = useState(false);
  const [reason, setReason] = useState("");
  const path = "/operator/clips/" + clip.id;
  const preview = useQuery({
    queryKey: ["operator", "preview", clip.id, clip.state],
    queryFn: ({signal}) => apiRequest<Report>(path + "/dry-run", {signal}),
    enabled: show, refetchInterval: show ? 15000 : false,
  });
  const change = useMutation({
    mutationFn: () => apiRequest(path + "/intervention", {
      method: "POST", body: JSON.stringify({reason, action: clip.held ? "release" : "hold"}),
    }),
    onSuccess: async () => {
      setReason("");
      await client.invalidateQueries({queryKey: ["operator"]});
    },
  });
  return <article className="space-y-3 border-t border-zinc-800 p-5">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0 flex-1">
        <h3 className="break-words font-medium">{clip.title}</h3>
        <p className="mt-1 text-sm text-zinc-400">{formatStatus(clip.state)} · {formatStatus(clip.review)}
          {clip.deadline && " · Review deadline " + localTime(clip.deadline)}</p>
      </div>
      <button className={button} aria-expanded={show} onClick={() => setShow(!show)}>{show ? "Close checks" : "Dry run"}</button>
    </div>
    {clip.held && <p className="break-words text-sm text-amber-300">Held · {clip.hold_reason}</p>}
    {clip.retries.map(r => <p key={r.action} className="text-xs text-zinc-400">
      {formatStatus(r.action)} · {formatStatus(r.outcome)} · {r.failures} failures {r.next && "· Retry " + localTime(r.next)}
    </p>)}
    {configured && !["queued","rejected","handoff_pending"].includes(clip.state) &&
      <form className="flex flex-wrap gap-2" onSubmit={e => {e.preventDefault(); change.mutate();}}>
        <input aria-label={"Reason for " + clip.title} placeholder="Reason for hold or release" required maxLength={2000}
          className="min-w-0 flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm"
          value={reason} onChange={e => setReason(e.target.value)} />
        <button className={button} disabled={!reason.trim() || change.isPending}>{clip.held ? "Release hold" : "Hold clip"}</button>
      </form>}
    {change.error && <p role="alert">{change.error.message}</p>}
    {show && <div className="rounded-lg bg-zinc-950 p-4 text-sm" aria-live="polite">
      {preview.isError ? preview.error.message : !preview.data ? "Checking…" : <>
        <h4>{preview.data.handoff.ready ? "Eligible for internal handoff" : "Internal handoff blocked"}</h4>
        <p className="my-2 text-zinc-400">Read-only check · No changes or external posts</p>
        <p className="mb-2 text-amber-300">{[...new Set([...preview.data.eligibility.blockers,
          ...preview.data.eligibility.warnings, ...preview.data.handoff.content_rights?.blockers ?? []])].map(formatStatus).join(" · ")}</p>
        <ul className="grid gap-1 md:grid-cols-2">{Object.entries(preview.data.handoff.checks).map(([label, ok]) =>
          <li key={label} className={ok ? "text-emerald-300" : "text-zinc-300"}>{ok ? "✓ " : "Missing · "}{formatStatus(label)}</li>)}</ul>
      </>}
    </div>}
  </article>;
}

export default function Autopilot() {
  const [page, setPage] = useState(1);
  const client = useQueryClient();
  const query = useQuery({ queryKey: ["operator","dashboard", page], refetchInterval: 10000,
    queryFn: ({signal}) => apiRequest<Dashboard>("/operator/autopilot?page=" + page, {signal}) });
  const policy = query.data?.policy;
  const config = policy?.configuration;
  const change = useMutation({
    mutationFn: () => apiRequest("/operator/policy", {method:"PUT", body:JSON.stringify({
      enabled: policy ? !config?.enabled : false, expected_updated_at: policy?.updated_at ?? null,
    })}),
    onSettled: () => Promise.all(["operator","profiles","ops-health"].map(key => client.invalidateQueries({queryKey:[key]}))),
  });
  const runCycle = useMutation({
    mutationFn: (dryRun: boolean) => apiRequest<{processed_count: number; failed: number; handoffs: {queued: number; blocked: number}}>("/operator/autopilot/run", {
      method: "POST",
      body: JSON.stringify({dry_run: dryRun, limit: 20}),
    }),
    onSettled: () => Promise.all(["operator", "distribution"].map(k => client.invalidateQueries({queryKey: [k]}))),
  });
  if (query.isError) return <div role="alert">{query.error.message} <button className={button} onClick={() => query.refetch()}>Retry</button></div>;
  if (!query.data) return <p>Loading automation policy…</p>;
  return <div className="space-y-6">
    <h1 className="text-3xl font-bold">Autopilot</h1>
    <section className="flex flex-wrap items-center justify-between gap-5 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
      <div className="space-y-2">
        <h2 className="font-semibold">{!policy ? "No policy configured" : config?.enabled ? "Policy enabled" : "Automation paused"}</h2>
        {config && <p className="text-sm text-zinc-300">Policy v{policy?.version} · {config.review.maximum_review_minutes} min maximum review · Automatic approval {config.automatic_approval_enabled ? "on" : "off"} · Internal queue {config.automatic_queue_handoff_enabled ? "on" : "off"}</p>}
        <p className="text-sm text-zinc-400">Run an autopilot pass to hand off approved clips into the Schedule publishing queue.</p>
      </div>
      <div className="flex flex-wrap gap-2">
        {policy && config?.enabled && (
          <button
            className={button}
            disabled={runCycle.isPending}
            onClick={() => runCycle.mutate(false)}
          >
            {runCycle.isPending ? "Running cycle…" : "Run handoff cycle now"}
          </button>
        )}
        <button className={button + " bg-indigo-600"} disabled={change.isPending} onClick={() => {
          if (!policy || config?.enabled || window.confirm("Allow the worker to approve and queue eligible clips under this policy?")) change.mutate();
        }}>{!policy ? "Create paused policy" : config?.enabled ? "Pause automation" : "Enable automation"}</button>
      </div>
      {change.error && <p role="alert">{change.error.message}</p>}
      {runCycle.error && <p role="alert" className="text-sm text-red-300">{runCycle.error.message}</p>}
      {runCycle.data && <p role="status" className="text-sm text-emerald-300">Reviewed {runCycle.data.processed_count} clips · {runCycle.data.failed} failed · {runCycle.data.handoffs.queued} queued internally · {runCycle.data.handoffs.blocked} handoffs blocked</p>}
    </section>
    {policy && !config?.enabled && <ReviewEditor key={policy.updated_at} policy={policy}/>}
    <section className="rounded-xl border border-zinc-800 bg-zinc-900">
      <h2 className="p-5 font-semibold">Clip activity · {query.data.total}</h2>
      {!query.data.total && <p className="p-5 text-zinc-400">Process a source to see its clips here.</p>}
      {query.data.clips.map(clip => <ClipControls key={clip.id} clip={clip} configured={!!policy} />)}
      <div className="flex items-center justify-end gap-3 p-4 text-sm">
        <button className={button} disabled={page === 1} onClick={() => setPage(page-1)}>Previous</button>
        Page {page}
        <button className={button} disabled={page*20 >= query.data.total} onClick={() => setPage(page+1)}>Next</button>
      </div>
    </section>
  </div>;
}

function ReviewEditor({policy}:{policy:NonNullable<Dashboard["policy"]>}) {
  const client = useQueryClient();
  const config = policy.configuration;
  const save = useMutation({
    mutationFn:(body:object)=>apiRequest("/operator/policy/review",{method:"PUT",body:JSON.stringify(body)}),
    onSettled:()=>Promise.all(["operator","profiles","ops-health"].map(key => client.invalidateQueries({queryKey:[key]}))),
  });
  return <details className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-5 text-sm">
    <summary className="cursor-pointer font-semibold">Review settings</summary>
    <p>To move from mandatory human approval to hybrid review, edit the profile. Changes keep automation paused. Existing deadlines stay in place. Changed policy settings may block prior export plans.</p>
    <form className="grid gap-3" onSubmit={e=>{
      e.preventDefault();
      const data=new FormData(e.currentTarget);
      const body:Record<string,unknown>={expected_updated_at:policy.updated_at};
      data.forEach((value,name)=>{if(name.endsWith("_minutes")) body[name]=Number(value);});
      for(const name of ["human_review_required","adaptive_review_enabled","automatic_queue_handoff_enabled"]) body[name]=data.has(name);
      save.mutate(body);
    }}>
      <label><input type="checkbox" name="human_review_required" defaultChecked={config.human_review_required || !config.automatic_approval_enabled}/> Require human approval</label>
      <label><input type="checkbox" name="automatic_queue_handoff_enabled" defaultChecked={config.automatic_queue_handoff_enabled}/> Allow internal queue handoff</label>
      <label><input type="checkbox" name="adaptive_review_enabled" defaultChecked={config.adaptive_review_enabled}/> Adapt review time to score</label>
      <div className="flex flex-wrap gap-3">{["exceptional","high","standard","maximum"].map(tier=>{
        const key=tier+"_review_minutes";
        return <label key={key}>{formatStatus(tier)} minutes <input type="number" required min={1} max={180}
          className="rounded border border-zinc-700 bg-zinc-950 p-2" name={key} defaultValue={config.review[key]}/></label>;
      })}</div>
      <button className={button} disabled={save.isPending}>Save review settings</button>
      {save.error && <p role="alert">{save.error.message}</p>}
    </form>
  </details>;
}
