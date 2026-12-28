"use client";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { formatStatus } from "@/utils/format";

type Rights = { evidence_id: string | null; basis: string | null; content_rights_confirmed: boolean; blockers: string[] };
const field = "rounded-md border border-zinc-700 bg-zinc-950 p-2 text-sm";
export function RightsEditor({id, legacy}: {id: string; legacy?: boolean}) {
  const [open, setOpen] = useState(false);
  const details = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    let frame = 0;
    function reveal() {
      if (location.hash !== "#rights-" + id || !details.current) return;
      details.current.open = true;
      frame = requestAnimationFrame(() => details.current?.scrollIntoView({block: "center"}));
    }
    reveal();
    window.addEventListener("hashchange", reveal);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("hashchange", reveal);
    };
  }, [id]);
  const client = useQueryClient();
  const url = "/operator/videos/" + id + "/rights";
  const query = useQuery({queryKey:["rights", id], queryFn:() => apiRequest<Rights>(url), enabled:open});
  const write = useMutation({
    mutationFn:(body:object) => apiRequest<Rights>(url, {method:"POST", body:JSON.stringify(body)}),
    onSuccess:data => {
      client.setQueryData(["rights", id], data);
      for (const key of ["operator", "distribution", "clip-readiness", "clip-details", "ops-health", "profiles", "clip-library", "clips", "approved-clips-for-handoff"]) void client.invalidateQueries({queryKey:[key]});
    },
    onError:() => void query.refetch(),
  });
  const rights = query.data;
  return <details ref={details} className="w-full text-sm" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary className="cursor-pointer text-indigo-300">Source rights{legacy && <span className="ml-2 text-amber-300">Evidence required</span>}</summary>
    {open && (query.isError ? <p role="alert">{query.error.message}</p> : !rights ? <p>Checking…</p> :
      <div className="mt-3 space-y-3">
        <p role="status">{rights.content_rights_confirmed ? "Current rights confirmed" : rights.blockers.map(formatStatus).join(" · ")} {rights.basis && " · " + formatStatus(rights.basis)}</p>
        <p className="text-zinc-400">Record only permissions you have verified. Use a document reference without credentials or private access links.</p>
        <form key={rights.evidence_id} className="grid gap-3 md:grid-cols-2" onSubmit={e => {
          e.preventDefault();
          const data = new FormData(e.currentTarget);
          const expiry = String(data.get("expiry") || "");
          write.mutate({basis:data.get("basis"), evidence_reference:data.get("reference"), verified_by:data.get("verifier"),
            editing_allowed:data.has("editing"), redistribution_allowed:data.has("distribution"),
            commercial_use_allowed:data.has("commercial"), expires_at:expiry ? new Date(expiry).toISOString() : null,
            expected_id:rights.evidence_id});
        }}>
          <select className={field} name="basis" aria-label="Rights basis" required defaultValue="">
            <option disabled value="">Select basis</option>
            {["owned","licensed","creator_permission","public_domain"].map(x => <option key={x} value={x}>{formatStatus(x)}</option>)}
          </select>
          <input className={field} name="reference" aria-label="Evidence reference" placeholder="Evidence reference" required maxLength={2000}/>
          <input className={field} name="verifier" aria-label="Verified by" placeholder="Verified by" required maxLength={200}/>
          <label>Expires locally (optional) <input className={field} type="datetime-local" name="expiry"/></label>
          <div className="flex flex-wrap gap-3">{["editing","distribution","commercial"].map(x =>
            <label key={x}><input type="checkbox" name={x}/> {formatStatus(x)}</label>)}</div>
          <button className={field} disabled={write.isPending}>Record verified permissions</button>
        </form>
        {rights.evidence_id && <button className="text-red-300" disabled={write.isPending} onClick={() => {
          const reason = window.prompt("Why are you revoking this evidence?");
          if (reason?.trim()) write.mutate({reason, expected_id:rights.evidence_id});
        }}>Revoke evidence</button>}
        {write.error && <p role="alert">{write.error.message}</p>}
      </div>)}
  </details>;
}
