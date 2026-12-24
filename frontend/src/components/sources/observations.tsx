"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { formatStatus } from "@/utils/format";

type Row = {
  id:string; kind:string; version:number; active:boolean; withdrawn_at:string|null;
  description:string; citation:string; observed_at:string; expires_at:string;
};
type Summary = {max_days: Record<string,number>; rows: Row[]};
const field = "min-w-0 rounded-lg border border-zinc-700 bg-zinc-950 p-2";

export function Observations({id}:{id:string}) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState("trend_data");
  const client = useQueryClient();
  const url = "/sources/"+id+"/observations";
  const query = useQuery({queryKey:["observations",id], enabled:open,
    queryFn:({signal})=>apiRequest<Summary>(url,{signal}), refetchInterval:open ? 60000 : false});
  const change = useMutation({
    mutationFn:(action:{withdraw:string}|{body:object}) => "withdraw" in action
      ? apiRequest(url+"/"+action.withdraw+"/withdraw",{method:"PUT"})
      : apiRequest(url,{method:"POST",body:JSON.stringify(action.body)}),
    onSettled:async()=>{await Promise.all([query.refetch(), client.invalidateQueries({queryKey:["operator"]})]);},
  });
  const current = query.data?.rows.find(row=>row.kind===kind);
  return <details className="w-full text-sm" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer text-indigo-300">Scoring evidence</summary>
    {open && <div className="mt-3 grid gap-3">
      <p>Use verified aggregate reports for this source. The summary can be sent to the scoring model during processing. Keep credentials, links and personal data out.</p>
      {query.error ? <p role="alert">{query.error.message}</p> : !query.data ? <p>Loading…</p> : <>
        <select className={field} aria-label="Evidence type" value={kind} onChange={e=>{setKind(e.target.value);change.reset();}} disabled={change.isPending}>
          {Object.keys(query.data.max_days).map(k=><option key={k} value={k}>{formatStatus(k)}</option>)}
        </select>
        {current && <div className="space-y-1 break-words">
          <p>{current.withdrawn_at ? "Withdrawn" : current.active ? "Current" : "Expired"} · {current.citation} · Expires {new Date(current.expires_at).toLocaleString()}</p>
          <p>{current.description}</p>
          {current.active && <button className={field} disabled={change.isPending} onClick={()=>{
            if(window.confirm("Withdraw this observation? Existing scores using it will require review.")) change.mutate({withdraw:current.id});
          }}>Withdraw</button>}
        </div>}
        <form className="grid gap-2" key={kind+":"+current?.version} onSubmit={e=>{
          e.preventDefault();
          const data=new FormData(e.currentTarget);
          const iso=(name:string)=>new Date(String(data.get(name))).toISOString();
          change.mutate({body:{kind,citation:data.get("citation"),description:data.get("description"),
            observed_at:iso("observed"),expires_at:iso("expires"),expected_version:current?.version??0,confirmed:data.has("confirmed")}});
        }}>
          <input className={field} name="citation" aria-label="Report identifier" placeholder="Report identifier" required minLength={3} maxLength={100}/>
          <textarea className={field} name="description" aria-label="Observation summary" placeholder="Summarize the reported evidence, time window and relevance" required minLength={12} maxLength={800}/>
          <p>Local time · Maximum validity {query.data.max_days[kind]} days from observation</p>
          <label>Observed <input className={field} type="datetime-local" name="observed" required/></label>
          <label>Expires <input className={field} type="datetime-local" name="expires" required/></label>
          <label><input type="checkbox" name="confirmed" required/> I checked the report and its relevance to this source.</label>
          <button className={field} disabled={change.isPending}>{current ? "Replace observation" : "Save observation"}</button>
        </form>
      </>}
      {change.error && <p role="alert">{change.error.message}</p>}
      {change.isSuccess && <p role="status">Updated. Existing scores are unchanged.</p>}
    </div>}
  </details>;
}
