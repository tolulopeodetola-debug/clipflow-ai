"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { formatStatus, formatDuration, formatBytes } from "@/utils/format";

type WorkerName = "processing" | "supervisor";
type Command = {worker: WorkerName; action: "start" | "stop" | "restart"; slots: number};
type Report = {
  managed: Record<WorkerName, {status:string; slots:number; restarts:number; last_exit?:number|null}>;
  workers: {mode?:string; worker_name:string; status:string; stale:boolean}[];
  resources: {memory_used_pct:number|null; disk_free:number; load_one_minute:number; cpu_count:number};
  running:number;effective_slots:number;
  generation_paused:boolean;
};
const button = "rounded-lg border border-white/15 px-3 py-1.5 hover:bg-white/10 disabled:opacity-40";

export function WorkerManager({queued}: {queued:number}) {
  const client = useQueryClient();
  const [slots, setSlots] = useState(2);
  const query = useQuery({queryKey:["worker-manager"], refetchInterval:10000, retry:false,
    queryFn:({signal})=>apiRequest<Report>("/operations/workers",{signal})});
  const metrics = useQuery({queryKey:["metrics"], refetchInterval:60000,
    queryFn:({signal})=>apiRequest<{median_processing_seconds:number|null; processing_samples:number}>("/operations/analytics",{signal})});
  const control = useMutation({
    mutationFn:(command:Command)=>apiRequest("/operations/workers", {method:"POST",
      headers:{"X-ClipFlow-Control":"local-only"},body:JSON.stringify(command)}),
    onSettled:()=>Promise.all(["worker-manager","ops-health","profiles"].map(key=>client.invalidateQueries({queryKey:[key]}))),
  });
  const d = query.data;
  if (query.isError) return <p role="alert" className="text-amber-300">Worker controls unavailable. Check the local API.</p>;
  if (!d) return <p>Reading worker state…</p>;
  const r = d.resources;
  const median = metrics.data?.median_processing_seconds;
  return <section id="workers" className="scroll-mt-24 space-y-4 rounded-2xl border border-white/10 bg-[#141419] p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="text-lg font-semibold">Local workers</h2>
      <label className="text-sm text-zinc-300">Slots on start or restart
        <select className="ml-2 rounded-lg border border-white/15 bg-zinc-900 p-1" value={slots} onChange={e=>setSlots(Number(e.target.value))}>
          {[1,2,3,4].map(n=><option key={n}>{n}</option>)}
        </select>
      </label>
    </div>
    <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-zinc-300">
      <span>CPU load · {r.load_one_minute} / {r.cpu_count} cores</span>
      <span>Memory · {r.memory_used_pct == null ? "Unknown" : "~" + r.memory_used_pct+"%"}</span>
      <span>Free disk · {formatBytes(r.disk_free)}</span><span>{d.running} running across profiles</span>
    </div>
    {d.managed.processing.status==="running" && <div className="space-y-1 text-sm">
      <p>{Math.max(0,d.effective_slots-d.running)} free · {d.effective_slots} effective of {d.managed.processing.slots} configured slots · one per profile</p>
      <progress aria-label="Occupied slots" max={d.managed.processing.slots} value={d.running} className="w-full accent-indigo-400"/>
    </div>}
    {(r.memory_used_pct!=null && r.memory_used_pct>=90 || r.disk_free<5*1024**3 || r.load_one_minute>r.cpu_count) &&
      <p className="text-sm text-amber-200">{r.disk_free<2*1024**3?"Managed processing pauses new jobs below 2 GB free.":"Managed processing limits new work to one slot while resources are constrained."} Running jobs continue.</p>}
    {(["processing","supervisor"] as const).map(worker=>{
      const m = d.managed[worker];
      const heartbeat = d.workers.find(w=>w.worker_name === worker);
      const managed = ["running","recovering","restarting","stopping"].includes(m.status);
      const external = !managed && heartbeat && !heartbeat.stale && !["not_started","stopped"].includes(heartbeat.status);
      const detail = worker === "processing" ? "Processes queued jobs across active profiles using installed Whisper and Ollama models." :
        "Previews automation, delivery and cleanup locally. Records check-ins without posting, downloading or deleting.";
      return <div key={worker} className="flex flex-wrap items-center justify-between gap-3 border-t border-white/10 pt-4">
        <div className="min-w-0 flex-1 basis-64">
          <h3 className="font-medium">{worker === "processing" ? "Processing" : "Supervisor preview"} <span className="ml-2 text-xs text-indigo-300">
            {external ? "Externally managed" : m.status === "unmanaged" ? "Not started here" : formatStatus(m.status)}
            {managed && ` · ${m.slots} slots · ${m.restarts} recoveries`}
          </span></h3>
          <p className="mt-1 text-sm leading-5 text-zinc-400">{detail} Last report · {heartbeat?.status==="healthy" && heartbeat.mode==="preview" ? "Preview healthy" : heartbeat?.status==="healthy" && heartbeat.mode==="execution" ? "Execution active" : formatStatus(heartbeat?.status ?? "unknown")}</p>
          {m.last_exit != null && <p className="mt-2 text-sm text-amber-300">Last exit {m.last_exit}. {m.last_exit===2 ? "Check for an existing worker or invalid start options." : "Check available memory, disk space and local model availability before restarting."}</p>}
        </div>
        <div className="flex gap-2 text-sm">{(["start","restart","stop"] as const).map(action=>
          <button key={action} aria-label={action+" "+worker} className={button}
            disabled={control.isPending || !!external || (action==="start" ? managed : action==="restart" ? m.status!=="running" : !managed || m.status==="stopping")}
            onClick={()=>{
              if (window.confirm(`${formatStatus(action)} ${worker} for all active profiles? ${action === "stop" ? "Allow active work to finish." : detail}`))
                control.mutate({worker,action,slots});
            }}>{formatStatus(action)}</button>)}</div>
      </div>;
    })}
    {control.error && <p role="alert" className="text-sm text-red-300">{control.error.message}</p>}
    {d.generation_paused && <p className="text-sm text-amber-300">Generation is paused. Check the global controls in Test crowd.</p>}
    <p className="text-xs text-zinc-400">One slot per profile. A crashed process can restart twice. Interrupted jobs require manual retry.
      {queued > 0 && (median ? ` This profile has about ${formatDuration(queued*median)} of queued work at its recent median, excluding wait time.` : " Queue duration unavailable until a job completes.")}</p>
  </section>;
}
