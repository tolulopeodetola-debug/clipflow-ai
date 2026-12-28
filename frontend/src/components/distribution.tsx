"use client";
import { Rescore } from "./clips/rescore";
import { profileUrl } from "@/lib/profile-store";
import Link from "next/link";
import { appConfig } from "@/config/app";
import { useState } from "react";
import { useOperations } from "@/hooks/use-dashboard";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { formatStatus, handoffMessage } from "@/utils/format";

type ConnectionInfo = {
  status: string;
  external_account_id: string | null;
  brand_handle: string | null;
  granted_scopes: string[];
  last_verified_at: string | null;
  last_error: string | null;
};

type Profile = {
  id: string;
  platform: string;
  handle: string;
  timezone: string;
  daily_limit: number;
  spacing_minutes: number;
  connected?: boolean;
  connection?: ConnectionInfo;
};

type DeliveryState = {
  state: string;
  attempt: number;
  recorded_at: string;
  retry_after: string | null;
  remote_id: string | null;
  release_url?: string | null;
};

type Plan = {
  id: string;
  destination_id: string;
  handoff_id: string;
  planned_at: string;
  updated_at: string;
  status: string;
  latest_delivery?: DeliveryState | null;
  delivery_mode:string;
  staged?: {media_sha256:string;issued_at:string;expires_at:string|null;needs_refresh:boolean}|null;
  manual_blocker:string|null;
  decision_history:Decision[];
};

type Calendar = {
  destinations: Profile[];
  handoffs: { id: string; title: string; clip_id: string; video_id: string; rights_confirmed: boolean; can_withdraw: boolean }[];
  plans: Plan[];
};

type Capability = {
  platform: string;
  delivery_mode: string;
  automatic_dispatch_enabled: boolean;
  requires_public_media_url: boolean;
  format_summary: string;
  gate_status: string;
  blockers: string[];
};

type CredentialsStatus = {
  live_publishing_enabled: boolean;
  openai_configured: boolean;
  youtube_oauth_configured: boolean;
  youtube_discovery_enabled: boolean;
  google_drive_enabled: boolean;
  meta_app_configured: boolean;
  meta_media_host_configured: boolean;
  r2_s3_media_host_configured?: boolean;
  x_app_configured: boolean;
  alert_webhook_configured?: boolean;
  transcription_provider?: string;
  framing_mode?: string;
  audio_loudnorm_enabled?: boolean;
  tiktok_mode: string;
};

type SlotRecommendation = {
  destination_id: string;
  platform: string;
  timezone: string;
  basis: string;
  sample_posts: number;
  recommended_hours: {
    local_hour: number;
    window_label: string;
    sample_posts: number;
    avg_views: number | null;
    avg_retention_pct: number | null;
  }[];
  note: string;
};

const field = "mt-1 w-full rounded-lg border border-zinc-700 bg-zinc-950 p-2";
const button = "rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold hover:bg-indigo-500 disabled:opacity-40";
const platforms = ["TikTok", "Instagram Reels", "Facebook Reels", "YouTube Shorts", "X", "Threads"];
const profileLabel = (a: Profile) => a.platform + " · @" + a.handle;

function localStamp(time:Date) {
  const two=(v:number)=>String(v).padStart(2,"0");
  return time.getFullYear()+"-"+two(time.getMonth()+1)+"-"+two(time.getDate())+"T"+two(time.getHours())+":"+two(time.getMinutes());
}

function WeekPlanner({data,now,move}:{data:Calendar;now:number;move:(p:Plan,stamp:string)=>void}) {
  const [offset,setOffset]=useState(0);
  const [selected,select]=useState("");
  const days=Array.from({length:7},(_,i)=>{
    const d=new Date(now);
    d.setHours(12,0,0,0);
    d.setDate(d.getDate()+offset+i);
    return {label:d.toLocaleDateString(undefined,{weekday:"short",month:"short",day:"numeric"}),date:localStamp(d).slice(0,10)};
  });
  const plans=data.plans.filter(p=>p.status==="planned" && !disposition(p));
  function movable(p:Plan) {
    return p.delivery_mode!=="suspended" && !p.latest_delivery && Date.parse(p.planned_at)>now && data.handoffs.some(h=>h.id===p.handoff_id && h.rights_confirmed);
  }
  function drop(id:string,day:string) {
    const plan=plans.find(p=>p.id===id && movable(p));
    if(!plan)return;
    const stamp=day+localStamp(new Date(plan.planned_at)).slice(10);
    select("");
    move(plan,stamp);
  }
  return <section id="week" className="scroll-mt-24 space-y-3 rounded-2xl border border-white/10 bg-zinc-900/70 p-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="font-semibold">Export calendar</h2>
      <div className="flex gap-2 text-sm">
        <button className={button} aria-label="Previous week" onClick={()=>setOffset(offset-7)}>←</button>
        <button className={button} onClick={()=>setOffset(0)}>Today</button>
        <button className={button} aria-label="Next week" onClick={()=>setOffset(offset+7)}>→</button>
      </div>
    </div>
    <p className="text-xs text-zinc-400">Device time · {selected?"Choose a new date below or cancel the move.":"Drag or select a future plan to propose another date. Save after checking the time."}</p>
    {selected && <button className="text-sm text-indigo-200" onClick={()=>select("")}>Cancel move</button>}
    <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4 xl:grid-cols-7">
      {days.map(({date,label})=><div key={date} className="min-h-20 min-w-0 space-y-2 rounded-lg bg-black/25 p-2 text-xs"
        onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();drop(e.dataTransfer.getData("application/x-clipflow-plan"),date)}}>
        {selected?<button className="text-indigo-300 underline" onClick={()=>drop(selected,date)}>Move to {label}</button>:<p className="text-zinc-400">{label}</p>}
        {plans.filter(p=>localStamp(new Date(p.planned_at)).startsWith(date)).sort((a,b)=>Date.parse(a.planned_at)-Date.parse(b.planned_at)).map(p=>
          <button key={p.id} draggable={movable(p)} disabled={!movable(p)} aria-pressed={selected===p.id}
            className="w-full rounded-md bg-indigo-400/20 p-2 text-left text-indigo-100 aria-pressed:ring-1 aria-pressed:ring-indigo-300 disabled:bg-white/5 disabled:text-zinc-400"
            onClick={()=>select(p.id)} onDragStart={e=>e.dataTransfer.setData("application/x-clipflow-plan",p.id)}>
            {localStamp(new Date(p.planned_at)).slice(11)}
            <span className="block truncate">{data.destinations.find(a=>a.id===p.destination_id)?.platform}</span>
            <span className="line-clamp-2 break-words">{data.handoffs.find(h=>h.id===p.handoff_id)?.title}</span>
          </button>)}
      </div>)}
    </div>
  </section>;
}

export function Distribution({ accounts = false }: { accounts?: boolean }) {
  const ops = useOperations();
  const [edit, setEdit] = useState<Plan | null>(null);
  const [selectedDestId, setSelectedDestId] = useState<string>("");
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["distribution"],
    queryFn: () => apiRequest<Calendar>("/distribution"),
    refetchInterval: 30000,
  });
  const credsQuery = useQuery({
    queryKey: ["credentials-status"],
    queryFn: () => apiRequest<CredentialsStatus>("/distribution/credentials-status"),
    refetchInterval: 60000,
  });
  const capsQuery = useQuery({
    queryKey: ["capabilities"],
    queryFn: () => apiRequest<{ platforms: Capability[] }>("/distribution/capabilities"),
    enabled: accounts,
  });
  const activeDestId = edit?.destination_id || selectedDestId || query.data?.destinations[0]?.id || "";
  const slotsQuery = useQuery({
    queryKey: ["recommended-slots", activeDestId],
    queryFn: () => apiRequest<SlotRecommendation>("/distribution/destinations/" + activeDestId + "/recommended-slots"),
    enabled: !accounts && Boolean(activeDestId),
  });
  const [proposal,setProposal]=useState("");
  const [approvedPage, setApprovedPage] = useState(1);
  const approvedClipsQuery = useQuery({
    queryKey: ["approved-clips-for-handoff", approvedPage],
    queryFn: () =>
      apiRequest<import("./clips/clip-api").ClipList>(
        "/clips?view=schedule&page_size=20&page=" + approvedPage
      ),
    enabled: !accounts,
    refetchInterval: 30000,
  });
  const ownerHandoff = useMutation({
    mutationFn: (clipId: string) =>
      apiRequest("/distribution/clips/" + clipId + "/owner-handoff", {
        method: "POST",
        body: JSON.stringify({ reason: "Owner direct handoff from Schedule" }),
      }),
    onSettled: () => Promise.all([
      client.invalidateQueries({ queryKey: ["ops-health"] }),
      client.invalidateQueries({ queryKey: ["profiles"] }),
      client.invalidateQueries({ queryKey: ["distribution"] }),
      client.invalidateQueries({ queryKey: ["approved-clips-for-handoff"] }),
      client.invalidateQueries({ queryKey: ["operator"] }),
    ]),
  });

  const withdraw = useMutation({
    mutationFn: ({id, reason}: {id: string; reason: string}) =>
      apiRequest<{clip_id:string}>("/distribution/handoffs/"+id+"/withdraw", {
        method:"POST", body:JSON.stringify({reason, confirmed_unpublished:true}),
      }),
    onSuccess: () => { setEdit(null); },
    onSettled: () => Promise.all(["ops-health","profiles","distribution","operator","clip-library","clips",
      "approved-clips-for-handoff","clip-details","clip-readiness","clip-reviews","clip-library-stats","metrics"]
      .map(key=>client.invalidateQueries({queryKey:[key]}))),
  });

  const refreshPlan = () => Promise.all(["ops-health","profiles","distribution","metrics","inventory","refill",
    "clip-readiness","clips","clip-library"].map(key=>client.invalidateQueries({queryKey:[key]})));
  const write = useMutation({
    mutationFn: ({ path, body, method = "POST" }: { path: string; body?: object; method?: string }) =>
      apiRequest("/distribution/" + path, { method, ...(body ? { body: JSON.stringify(body) } : {}) }),
    onSuccess: () => setEdit(null),
    onSettled: refreshPlan,
  });
  const preview = useMutation({
    mutationFn: (body: object) =>
      apiRequest<{ destination_time: string; timezone: string; planned_count: number; daily_limit: number }>(
        "/distribution/plans/preview",
        { method: "POST", body: JSON.stringify(body) },
      ),
  });
  const data = query.data;
  const creds = credsQuery.data;
  if (query.isError) return <p role="alert">{query.error.message} <button className={button} onClick={() => query.refetch()}>Retry</button></p>;
  if (!data) return <p>Loading destinations…</p>;

  return <div className="space-y-6">
    <h1 className="text-3xl font-bold">{accounts ? "Accounts" : "Schedule"}</h1>
    <p className="rounded-lg border border-amber-700/40 bg-amber-900/10 p-4 text-sm text-amber-200">
      {creds?.live_publishing_enabled
        ? "Only plans with current, explicit approval can publish automatically. All new plans start as manual exports."
        : "Manual export only. Live publishing is disabled."}
    </p>
    {!accounts && <div className="flex flex-wrap gap-4 text-sm">
      {!!ops.data?.overdue_exports && <Link href="#plans" className="text-amber-300">Check past-due exports ({ops.data.overdue_exports}) before retrying →</Link>}
      <Link href="#week" className="text-indigo-300">Open calendar →</Link>
    </div>}
    {!accounts && !!data.plans.some(p=>p.delivery_mode==="reported_posted") &&
      <Link className="block text-sm text-amber-300" href="#plans">Owner-reported posts need independent verification. Review history →</Link>}
    {write.error && <p role="alert" className="text-red-300">{write.error.message}</p>}
    {accounts ? <>
      {creds && (
        <details className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-4 text-sm">
          <summary>Server setup and integrations</summary>
          <p className="text-xs text-zinc-400">Checks presence of server environment variables only. Secrets are never sent to the browser or stored in SQLite.</p>
          <div className="grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4">
            {[
              ["Live publishing gate", creds.live_publishing_enabled],
              ["OpenAI API key", creds.openai_configured],
              ["YouTube Desktop OAuth", creds.youtube_oauth_configured],
              ["YouTube Discovery API", creds.youtube_discovery_enabled],
              ["Google Drive Import", creds.google_drive_enabled],
              ["Meta App (IG/FB/Threads)", creds.meta_app_configured],
              ["R2/S3 Media Staging", Boolean(creds.r2_s3_media_host_configured || creds.meta_media_host_configured)],
              ["X API App", creds.x_app_configured],
              ["Alert Webhook", Boolean(creds.alert_webhook_configured)],
              ["Audio Loudnorm (-14 LUFS)", Boolean(creds.audio_loudnorm_enabled)],
            ].map(([label, ok]) => (
              <div key={String(label)} className="flex items-center justify-between rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2">
                <span className="text-zinc-300">{String(label)}</span>
                <span className={ok ? "font-medium text-emerald-400" : "text-zinc-500"}>
                  {ok ? "Configured" : "Not set"}
                </span>
              </div>
            ))}
          </div>
          <p className="text-xs text-zinc-400">
            Active defaults · Transcription: <span className="text-zinc-200">{creds.transcription_provider ?? "local"}</span> · Framing: <span className="text-zinc-200">{creds.framing_mode ?? "pad"}</span>
          </p>
        </details>
      )}

      <details open={!data.destinations.length} className="space-y-3">
      <summary className="text-sm text-indigo-300">Add destination</summary>
      <form className="grid gap-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5 text-sm sm:grid-cols-2" onSubmit={e => {
        e.preventDefault();
        const values = new FormData(e.currentTarget);
        write.mutate({
          path: "destinations",
          body: {
            ...Object.fromEntries(values),
            daily_limit: Number(values.get("daily_limit")),
            spacing_minutes: Number(values.get("spacing_minutes")),
          },
        });
      }}>
        <label>Platform<select className={field} name="platform">{platforms.map(p => <option key={p}>{p}</option>)}</select></label>
        <label>Account handle<input className={field} required name="handle" placeholder="@channel" maxLength={100} /></label>
        <label>Destination time zone<input className={field} required name="timezone_name" defaultValue={Intl.DateTimeFormat().resolvedOptions().timeZone} /></label>
        <label>Daily limit<input className={field} required name="daily_limit" type="number" min={1} max={1000} /></label>
        <label>Minimum spacing in minutes<input className={field} required name="spacing_minutes" type="number" min={1} max={1440} /></label>
        <button className={button + " self-end"} disabled={write.isPending}>Save destination</button>
      </form>
      </details>

      {data.destinations.map(a => <article key={a.id} className="space-y-3 rounded-xl border border-zinc-800 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-semibold">{profileLabel(a)}</h2>
          <span className={`rounded-full border px-2.5 py-0.5 text-xs ${
            a.connected ? "border-emerald-700 bg-emerald-950/40 text-emerald-300" : "border-zinc-700 text-zinc-300"
          }`}>
            {formatStatus(a.connection?.status ?? "disconnected")}
          </span>
        </div>
        <p className="text-sm text-zinc-400">
          {a.timezone} · {a.daily_limit} per day · {a.spacing_minutes} min apart
          {a.connection?.external_account_id ? ` · Account ${a.connection.external_account_id}` : " · Manual export"}
        </p>

        {a.platform !== "TikTok" && (
          <AccountConnectionPanel
            destination={a}
            busy={write.isPending}
            onConnect={(body) => write.mutate({ path: `destinations/${a.id}/connect`, body })}
            onDisconnect={() => {
              if (window.confirm(`Disconnect ${profileLabel(a)} and remove its Keychain grant?`)) {
                write.mutate({ path: `destinations/${a.id}/disconnect` });
              }
            }}
          />
        )}

        <form className="flex flex-wrap items-end gap-2 text-xs" onSubmit={e => {
          e.preventDefault();
          const raw = String(new FormData(e.currentTarget).get("brand_handle") || "").trim();
          write.mutate({
            path: `destinations/${a.id}/brand`,
            method: "PUT",
            body: { brand_handle: raw || null },
          });
        }}>
          <label className="text-zinc-400">
            Channel brand handle (optional)
            <input
              name="brand_handle"
              defaultValue={a.connection?.brand_handle ?? ""}
              placeholder="@BrandMark"
              maxLength={24}
              className="mt-1 block rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-sm text-zinc-100"
            />
          </label>
          <button disabled={write.isPending} className="rounded-lg border border-zinc-700 px-3 py-1.5 hover:bg-zinc-800">
            Save brand
          </button>
        </form>
        {a.platform === "YouTube Shorts" && <p className="break-all text-xs text-zinc-400">
          YouTube destination ID · {a.id} · OAuth grants stay strictly in macOS Keychain.
        </p>}
      </article>)}

      {capsQuery.data && (
        <details className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-4 text-sm">
          <summary>Platform requirements and limits</summary>
          <div className="grid gap-3 md:grid-cols-2">
            {capsQuery.data.platforms.map(cap => (
              <article key={cap.platform} className="space-y-1.5 rounded-lg border border-zinc-800 bg-zinc-950 p-4 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-zinc-100">{cap.platform}</h3>
                  <span className="rounded border border-zinc-700 px-2 py-0.5 text-zinc-300">{formatStatus(cap.delivery_mode)}</span>
                </div>
                <p className="text-zinc-300">{cap.format_summary}</p>
                {cap.requires_public_media_url && (
                  <p className="text-amber-300">Requires managed HTTPS media URL hosting for API container upload.</p>
                )}
                <ul className="list-disc pl-4 text-zinc-400">
                  {cap.blockers.map(b => <li key={b}>{b}</li>)}
                </ul>
              </article>
            ))}
          </div>
        </details>
      )}

      <Link href="/schedule" className="block text-indigo-300">Open schedule →</Link>
    </> : <>
      {(() => {
        if (approvedClipsQuery.isError) return <p role="alert">Unable to check approved clips.</p>;
        const result = approvedClipsQuery.data;
        if (!result) return <p>Checking approvals…</p>;
        const readyApproved = result.clips;
        if (!readyApproved.length) return null;
        return (
          <section className="space-y-3 rounded-xl border border-indigo-500/30 bg-zinc-900 p-5 text-sm">
            <div>
              <h2 className="font-semibold">Approved clips awaiting checks</h2>
              <p className="mt-1 text-xs text-zinc-400">
                Scheduling requires a human decision, a valid render, technical checks and documented rights.
              </p>
            </div>
            {ownerHandoff.error && <p role="alert" className="text-xs text-red-300">{ownerHandoff.error.message}</p>}
            <div className="divide-y divide-zinc-800">
              {readyApproved.map(clip => (
                <div key={clip.clip_id} className="flex flex-wrap items-center justify-between gap-3 py-2.5">
                  <div>
                    <Link className="font-medium text-zinc-100 hover:underline" href={`/clips?clip=${clip.clip_id}`}>{clip.title}</Link>
                    <p className="text-xs text-zinc-400">
                      {clip.duration_seconds.toFixed(1)}s · QC {formatStatus(clip.quality_status)}
                    </p>
                  </div>
                  {clip.handoff_blockers?.length ? <div className="max-w-md text-xs text-amber-200">
                    <ol className="list-inside list-decimal space-y-1">{clip.handoff_blockers.map(issue=><li className="text-sm" key={issue}>
                      {handoffMessage(issue)}{" "}
                      {issue==="human_hold"?<Link href="/autopilot" className="underline">Review hold →</Link>:
                       issue==="reopen_and_confirm_intentional_reuse" || issue==="human_approval_required" || issue==="identical_clip_already_approved_or_queued" ?
                       <Link className="underline" href={"/clips?clip="+clip.clip_id}>Review decision →</Link>:null}
                    </li>)}</ol>
                    <Rescore clip={clip}/>
                    <Link className="mt-1 inline-block underline" href={clip.rights_confirmed ? `/clips?clip=${clip.clip_id}` : `/sources#rights-${clip.video_id}`}>
                      {clip.rights_confirmed ? "Inspect clip" : "Review source permission"} →
                    </Link>
                  </div> :
                  <button
                    type="button"
                    disabled={ownerHandoff.isPending}
                    className={button}
                    onClick={() => ownerHandoff.mutate(clip.clip_id)}
                  >
                    {ownerHandoff.isPending && ownerHandoff.variables === clip.clip_id
                      ? "Handing off…"
                      : "Check and send to schedule"}
                  </button>}
                </div>
              ))}
            </div>
            {result.total_pages > 1 && <div className="flex items-center justify-between">
              <button disabled={result.page <= 1} onClick={()=>setApprovedPage(result.page - 1)}>← Previous</button>
              <span>{result.page} / {result.total_pages}</span>
              <button disabled={result.page >= result.total_pages} onClick={()=>setApprovedPage(result.page + 1)}>Next →</button>
            </div>}
          </section>
        );
      })()}
      {withdraw.error && <p role="alert" className="text-red-300">{withdraw.error.message}</p>}
      {withdraw.data && <Link href={`/reviews?clip=${withdraw.data.clip_id}`} className="block text-indigo-300 underline">Returned to review. Open clip →</Link>}
      {data.handoffs.some(h => h.can_withdraw) && <details className="space-y-3 rounded-xl border border-white/10 p-4 text-sm">
        <summary>Return an unused handoff to review</summary>
        <p className="text-zinc-400">Cancel all plans first. Clips with delivery activity stay locked for reconciliation.</p>
        {data.handoffs.filter(h => h.can_withdraw).map(h =>
          <form key={h.id} className="space-y-3 border-t border-white/10 pt-3" onSubmit={e=>{
            e.preventDefault();
            const reason = String(new FormData(e.currentTarget).get("reason")).trim();
            if (reason.length >= 3 && window.confirm("Withdraw this handoff and reopen the clip for review?")) withdraw.mutate({id:h.id,reason});
          }}>
            <p className="font-medium">{h.title}</p>
            <input name="reason" required minLength={3} maxLength={1000} pattern=".*\S.*\S.*\S.*" aria-label="Withdrawal reason" placeholder="Reason for withdrawal" className={field}/>
            <label className="flex items-center gap-2"><input type="checkbox" required/>I checked the destinations and nothing was posted.</label>
            <button disabled={withdraw.isPending || write.isPending} className={button}>Withdraw and reopen</button>
          </form>)}
      </details>}
      {!data.destinations.length ? <Link href="/accounts" className="text-indigo-300">Add a destination profile →</Link> :
        !data.handoffs.length ? <p>No active handoffs. Approve a clip in <Link className="text-indigo-300 underline" href="/reviews">Reviews</Link> or <Link className="text-indigo-300 underline" href="/autopilot">inspect Autopilot →</Link></p> :
        !data.handoffs.some(h => h.rights_confirmed && (!edit || edit.handoff_id === h.id)) ?
          <div className="space-y-2 rounded-xl border border-amber-400/20 bg-amber-400/5 p-4 text-sm text-amber-200">
            <p>Verify source permissions before scheduling these queued clips.</p>
            {data.handoffs.filter(h => !h.rights_confirmed).map(h =>
              <Link key={h.id} className="block underline" href={`/sources#rights-${h.video_id}`}>{h.title} →</Link>)}
            {edit && <button type="button" onClick={() => { preview.reset(); setEdit(null); }}>Stop editing</button>}
          </div> :
        <form id="slot-editor" onChange={() => preview.reset()} key={edit ? edit.id+proposal : "new"} className="grid gap-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5 text-sm md:grid-cols-2" onSubmit={e => {
          e.preventDefault();
          const v = new FormData(e.currentTarget);
          if (localStamp(new Date(String(v.get("time")))) !== v.get("time")) {
            window.alert("This local time does not exist. Choose another time."); return;
          }
          const body = {
            destination_id: edit?.destination_id ?? v.get("destination"),
            handoff_id: edit?.handoff_id ?? v.get("handoff"),
            planned_at: new Date(String(v.get("time"))).toISOString(),
            expected_updated_at: edit?.updated_at ?? null,
          };
          if ((e.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "preview") preview.mutate(body);
          else if (!edit || window.confirm("Clear any publishing approval and reschedule as a manual export to "+new Date(body.planned_at).toLocaleString()+" on this device?")) {
            preview.reset(); write.mutate({ path: "plans", method: "PUT", body });
          }
        }}>
          <label>Destination
            <select
              name="destination"
              className={field}
              disabled={!!edit}
              defaultValue={edit?.destination_id ?? activeDestId}
              onChange={e => setSelectedDestId(e.target.value)}
            >
              {data.destinations.map(a => <option key={a.id} value={a.id}>{profileLabel(a)}</option>)}
            </select>
          </label>
          <label>Queued clip<select className={field} name="handoff" disabled={!!edit} defaultValue={edit?.handoff_id ?? data.handoffs.find(h => h.rights_confirmed)?.id}>
            {data.handoffs.filter(h => h.rights_confirmed).map(h => <option key={h.id} value={h.id}>{h.title}</option>)}
          </select></label>
          {data.handoffs.some(h => !h.rights_confirmed) && <div className="text-xs text-amber-200">
            {data.handoffs.filter(h => !h.rights_confirmed).map(h =>
              <Link key={h.id} className="block underline" href={`/sources#rights-${h.video_id}`}>Verify permissions for {h.title} →</Link>)}
          </div>}
          <label>Time on this device<input required type="datetime-local" defaultValue={edit?proposal:""} className={field} name="time" /></label>
          <div className="flex flex-wrap gap-3 self-end">
            <button value="preview" className={button} disabled={preview.isPending || write.isPending}>Check time</button>
            <button className={button} disabled={write.isPending || preview.isPending}>{edit ? "Reschedule" : "Plan manual export"}</button>
            {edit && <button type="button" onClick={() => { preview.reset(); setEdit(null); }}>Stop editing</button>}
          </div>
          {preview.error && <p role="alert">{preview.error.message}</p>}
          {preview.data && <p role="status">Available at {preview.data.destination_time} ({preview.data.timezone}) · {preview.data.planned_count} of {preview.data.daily_limit} daily slots including this plan. Nothing saved.</p>}
        </form>}

      {slotsQuery.data && (
        <section className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-900 p-4 text-sm">
          <h2 className="font-semibold">Recommended posting windows ({slotsQuery.data.timezone})</h2>
          {slotsQuery.data.recommended_hours.length > 0 ? (
            <div className="flex flex-wrap gap-2">
              {slotsQuery.data.recommended_hours.map(slot => (
                <span key={slot.local_hour} className="rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-xs">
                  {slot.window_label} · {slot.sample_posts} post(s){slot.avg_views !== null ? ` · avg ${slot.avg_views} views` : ""}
                </span>
              ))}
            </div>
          ) : (
            <p className="text-xs text-zinc-400">{slotsQuery.data.note}</p>
          )}
        </section>
      )}

      <WeekPlanner data={data} now={query.dataUpdatedAt} move={(p,stamp)=>{
        if (localStamp(new Date(stamp))!==stamp || Date.parse(stamp)<=Date.now()) {
          window.alert("Choose a valid future time on this device."); return;
        }
        setEdit(p);setProposal(stamp);
        preview.mutate({handoff_id:p.handoff_id,destination_id:p.destination_id,planned_at:new Date(stamp).toISOString(),expected_updated_at:p.updated_at});
        requestAnimationFrame(()=>document.querySelector<HTMLElement>("#slot-editor")?.scrollIntoView({block:"center"}));
      }}/>
      <h2 id="plans" className="scroll-mt-24 text-lg font-semibold">Export plans ({data.plans.length})</h2>
      {data.plans.map(p => {
        const account = data.destinations.find(a => a.id === p.destination_id);
        const handoff = data.handoffs.find(h => h.id === p.handoff_id);
        if (!account || !handoff) return null;
        const deliveryState = p.latest_delivery?.state;
        const canReconcile = deliveryState && ["submitting", "unknown", "accepted"].includes(deliveryState);
        const isVerified = deliveryState === "verified";
        const due = p.status==="planned" && !isVerified && Date.parse(p.planned_at)<=query.dataUpdatedAt;
        const expiry=p.decision_history[0]?.expires_at;
        const expired=!!expiry && Date.parse(expiry)<=query.dataUpdatedAt;
        const locked = disposition(p) || p.delivery_mode==="suspended" || (due && p.delivery_mode!=="confirmed_unpublished");
        return <article key={p.id} className="space-y-3 rounded-xl border border-zinc-800 p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-semibold">{handoff.title}</h2>
            {p.latest_delivery && (
              <span className="rounded-full border border-zinc-700 px-2.5 py-0.5 text-xs text-zinc-300">
                Delivery: {formatStatus(p.latest_delivery.state)}{p.latest_delivery.remote_id ? ` · ${p.latest_delivery.remote_id}` : ""}
              </span>
            )}
          </div>
          <p className="text-sm text-zinc-300">{profileLabel(account)} · {disposition(p)?"Closed":formatStatus(p.status)} · {new Date(p.planned_at).toLocaleString(undefined, { timeZone: account.timezone })} {account.timezone}</p>
          {p.status === "planned" && !disposition(p) && !handoff.rights_confirmed &&
            <Link className="block text-sm text-amber-200 underline" href={`/sources#rights-${handoff.video_id}`}>Export blocked. Review source permissions →</Link>}
          <DecisionPanel key={p.updated_at+"-"+deliveryState} plan={p} account={account} due={due} expired={expired} live={!!creds?.live_publishing_enabled}/>
          {["Instagram Reels", "Facebook Reels"].includes(account.platform) && p.status === "planned" &&
            <ReelsPreview key={p.updated_at} plan={p} />}
          {["TikTok", "X", "Threads"].includes(account.platform) && p.status === "planned" &&
            <PlatformPreflight key={p.updated_at} plan={p} platform={account.platform} />}
          {["Instagram Reels", "Threads"].includes(account.platform) && p.status === "planned" && !locked && handoff.rights_confirmed && (
            <StageMediaControl plan={p} enabled={!!creds?.live_publishing_enabled && !!creds.r2_s3_media_host_configured} />
          )}

          {p.status === "planned" && account.platform !== "TikTok" && account.connected && (
            <div className="flex flex-wrap items-center gap-2 pt-1 text-xs">
              {due && !expired && p.delivery_mode==="automatic" && (!deliveryState || deliveryState==="retry_wait") && <button
                disabled={write.isPending || !handoff.rights_confirmed || !creds?.live_publishing_enabled}
                className={button} onClick={()=>{
                  if(window.confirm("Submit this exact approved plan now?"))write.mutate({path:"plans/"+p.id+"/publish",
                    body:{authorized:true,decision_id:p.decision_history[0].id}});
                }}>Submit approved plan</button>}
              {canReconcile && (
                <button
                  disabled={write.isPending}
                  className="rounded-lg border border-amber-700 px-3 py-1.5 text-amber-200 hover:bg-amber-950/50"
                  onClick={() => write.mutate({ path: `plans/${p.id}/reconcile` })}
                >
                  Reconcile receipt
                </button>
              )}
              {isVerified && (
                <button
                  disabled={write.isPending}
                  className="rounded-lg border border-indigo-700 px-3 py-1.5 text-indigo-200 hover:bg-indigo-950/50"
                  onClick={() => write.mutate({ path: `plans/${p.id}/sync-metrics` })}
                >
                  Sync live metrics
                </button>
              )}
            </div>
          )}

          {p.latest_delivery && <DeliveryTimeline planId={p.id} />}
          <div className="flex flex-wrap gap-4 text-sm text-indigo-300">
            {p.latest_delivery?.release_url && (
              <a
                href={p.latest_delivery.release_url}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium text-emerald-300 hover:text-emerald-200"
              >
                View Live Post ↗
              </a>
            )}
            {!p.manual_blocker && !locked && handoff.rights_confirmed && <a href={profileUrl(appConfig.apiBaseUrl.replace(/\/$/, "") + "/distribution/plans/" + p.id + "/download")}>Download MP4</a>}
            <button disabled={locked || write.isPending || !handoff.rights_confirmed || !!p.latest_delivery} className="disabled:opacity-40" onClick={() => { preview.reset(); setProposal(localStamp(new Date(p.planned_at))); setEdit(p); requestAnimationFrame(()=>document.getElementById("slot-editor")?.scrollIntoView({block:"center"})); }}>Reschedule</button>
            {p.status === "planned" && !disposition(p) && !p.latest_delivery && <button disabled={locked || write.isPending} onClick={() => {
              if (window.confirm("Cancel this plan? The clip stays queued until you withdraw its handoff.")) write.mutate({ path: "plans/" + p.id + "/cancel", body: { expected_updated_at: p.updated_at } });
            }}>Cancel plan</button>}
            <Link href={`/clips?clip=${handoff.clip_id}`}>Inspect clip</Link>
          </div>
        </article>;
      })}
    </>}
  </div>;
}

function AccountConnectionPanel({
  destination,
  busy,
  onConnect,
  onDisconnect,
}: {
  destination: Profile;
  busy: boolean;
  onConnect: (body: { external_account_id: string; access_token?: string }) => void;
  onDisconnect: () => void;
}) {
  if (destination.connected) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-900/50 bg-emerald-950/20 px-3 py-2 text-xs">
        <span className="text-emerald-200">
          Connected · ID {destination.connection?.external_account_id}
          {destination.connection?.last_verified_at ? ` · Verified ${new Date(destination.connection.last_verified_at).toLocaleString()}` : ""}
        </span>
        <button
          disabled={busy}
          className="rounded border border-zinc-700 px-2.5 py-1 text-zinc-200 hover:bg-zinc-800"
          onClick={onDisconnect}
        >
          Disconnect
        </button>
      </div>
    );
  }

  const isYouTube = destination.platform === "YouTube Shorts";
  return (
    <details className="rounded-lg border border-zinc-800 bg-zinc-950 p-3 text-xs">
      <summary className="cursor-pointer font-medium text-indigo-300">
        {isYouTube ? "Connect YouTube account (Google OAuth)" : `Connect ${destination.platform} account (Keychain)`}
      </summary>
      <form
        className="mt-3 grid gap-2 sm:grid-cols-2"
        onSubmit={e => {
          e.preventDefault();
          const fd = new FormData(e.currentTarget);
          const external_account_id = String(fd.get("external_account_id") || "").trim();
          const token = String(fd.get("access_token") || "").trim();
          onConnect(isYouTube ? { external_account_id } : { external_account_id, access_token: token });
        }}
      >
        <label className="text-zinc-300">
          {isYouTube ? "YouTube Channel ID (UC…)" : `${destination.platform} Account / Page ID`}
          <input
            name="external_account_id"
            required
            placeholder={isYouTube ? "UCxxxxxxxxxxxxxxxxxxxxxx" : "178414..."}
            className="mt-1 w-full rounded border border-zinc-700 bg-zinc-900 p-1.5 text-zinc-100"
          />
        </label>
        {!isYouTube && (
          <label className="text-zinc-300">
            OAuth Access Token (stored in macOS Keychain only)
            <input
              name="access_token"
              type="password"
              required
              autoComplete="off"
              className="mt-1 w-full rounded border border-zinc-700 bg-zinc-900 p-1.5 text-zinc-100"
            />
          </label>
        )}
        <button
          disabled={busy}
          className="rounded-lg bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-500 disabled:opacity-40 sm:col-span-2"
        >
          {isYouTube ? "Sign in with Google & verify channel" : `Bind ${destination.platform} credential`}
        </button>
      </form>
    </details>
  );
}

type PostSettings = {privacy:string;made_for_kids:boolean;synthetic_media:boolean};
type Decision = {id:number;media_sha256:string|null;account:string|null;planned_at:string|null;expires_at:string|null;state:string;reason:string;recorded_at:string;settings:PostSettings|null;post_url:string|null;published_at:string|null};
type Approval = {fingerprint:string;media_sha256:string;account:string;handle:string;title:string;description:string;planned_at:string;settings:PostSettings};
const labels:Record<string,string> = {
  manual:"Manual export only", awaiting_approval:"Awaiting approval", automatic:"Automatic publishing approved",
  suspended:"Suspended", confirmed_unpublished:"Confirmed unpublished", reported_posted:"Reported posted by owner",
  abandoned:"Closed without posting",
};
function disposition(p:Plan) {
  return ["reported_posted","abandoned"].includes(p.delivery_mode) || p.latest_delivery?.state==="verified";
}
function DecisionPanel({plan,account,due,live,expired}:{expired:boolean;plan:Plan;account:Profile;due:boolean;live:boolean}) {
  const client=useQueryClient();
  const root="/distribution/plans/"+plan.id;
  const mode=plan.delivery_mode;
  const recent=plan.decision_history[0];
  const delivery=plan.latest_delivery?.state;
  const uncertain=delivery && ["submitting","unknown","accepted"].includes(delivery);
  const youtube=account.platform==="YouTube Shorts";
  const canPrepare=account.platform!=="TikTok" && (account.connected || youtube) && (!delivery || delivery==="retry_wait");
  const [action,setAction]=useState("");
  const prepare=useMutation({
    mutationFn:(settings:PostSettings|null)=>apiRequest<Approval>(root+"/approval-preview",{
      method:"POST",body:JSON.stringify({settings})}),retry:false,
  });
  const decide=useMutation({
    mutationFn:(body:object)=>apiRequest(root+"/decisions",{method:"POST",body:JSON.stringify({
      expected_updated_at:plan.updated_at,...body})}),retry:false,
    onSettled:()=>Promise.all(["distribution","profiles","ops-health","metrics","inventory","refill","clips","clip-library","clip-readiness"].map(key=>
      client.invalidateQueries({queryKey:[key]}))),
  });
  const ready=prepare.data;
  const closed=disposition(plan) || plan.status!=="planned";
  return <section className="space-y-3 text-sm">
    <div className="flex flex-wrap items-center gap-3">
      <span className="rounded-lg bg-white/5 px-2.5 py-1.5">{expired && !closed?"Approval expired":labels[mode]}</span>
      {recent?.post_url && <a className="text-indigo-200 underline" href={recent.post_url} target="_blank" rel="noopener noreferrer">Open reported post ↗</a>}
      {mode==="automatic" && !closed && <span className="text-xs text-amber-200">{expired?"Review the plan again before publishing.":recent?.expires_at && "Expires "+new Date(recent.expires_at).toLocaleString()+". Rescheduling clears approval."}</span>}
    </div>
    {mode==="reported_posted" && <p className="text-zinc-400">Recorded as posted. Automatic refill and cleanup protections remain until provider verification. Avoid reposting. <Link className="underline" href="/discovery#refill">See refill checks →</Link></p>}
    {due && !closed && <p className="rounded-lg border border-amber-400/25 bg-amber-400/5 p-3 text-amber-200">
      {uncertain?"Submission unresolved. Reconcile the provider receipt before any retry.":
       mode==="confirmed_unpublished"?"Destination checked. You can reschedule or close this plan.":
       "Past due · No verified receipt. Check the destination before acting. Suspend this plan if the outcome is uncertain."}
    </p>}
    {!closed && <div className="space-y-3">
      <label className="block text-zinc-300">Plan action
        <select value={action} disabled={prepare.isPending || decide.isPending} onChange={e=>{setAction(e.target.value);prepare.reset();decide.reset()}} className={field}>
          <option value="">Choose an action</option>
          {mode!=="suspended" && <option value="suspended">Suspend delivery</option>}
          {!uncertain && <>
            {due && <option value="confirmed_unpublished">Record that nothing was posted</option>}
            <option value="reported_posted">Record manual publication</option>
            {(!due || mode==="confirmed_unpublished") && <option value="abandoned">Close without posting</option>}
            {mode!=="manual" && <option value="manual">Return to manual export</option>}
            {account.platform!=="TikTok" && <option value="awaiting_approval">Request publishing approval</option>}
            {canPrepare && <option value="automatic">Review automatic publishing settings</option>}
          </>}
        </select>
      </label>
      {action==="automatic" && <form className="grid gap-3 sm:grid-cols-3" onChange={()=>prepare.reset()} onSubmit={e=>{
        e.preventDefault();
        const fields=new FormData(e.currentTarget);
        prepare.mutate(youtube?{privacy:String(fields.get("visibility")),made_for_kids:fields.get("kids")==="yes",synthetic_media:fields.get("synthetic")==="yes"}:null);
      }}>
        {youtube && <>
          <label>Visibility<select name="visibility" className={field} required disabled={prepare.isPending} defaultValue="">
            <option disabled value="">Choose</option><option value="private">Private</option><option value="unlisted">Unlisted</option><option value="public">Public</option>
          </select></label>
          {[["kids","Made for children?"],["synthetic","Contains realistic synthetic media?"]].map(([key,label])=>
            <label key={key}>{label}<select name={key} required disabled={prepare.isPending} className={field} defaultValue="">
              <option value="" disabled>Choose</option><option value="yes">Yes</option><option value="no">No</option>
            </select></label>)}
        </>}
        <button className={button} disabled={prepare.isPending}>Preview exact submission</button>
      </form>}
      {ready && <div className="space-y-2 break-words rounded-lg border border-white/15 p-3">
        <strong>{ready.title}</strong><p>{ready.description}</p>
        <p>{account.platform} · @{ready.handle} · account {ready.account || "unconnected"} · {new Date(ready.planned_at).toLocaleString()}</p>
        {youtube && <p>{formatStatus(ready.settings.privacy)} · Children’s content {ready.settings.made_for_kids?"Yes":"No"} · Synthetic media {ready.settings.synthetic_media?"Yes":"No"}</p>}
        <p className="break-all text-xs text-zinc-400">Video SHA-256 · {ready.media_sha256}</p>
        {(!live || !ready.account) && <p className="text-amber-200">Preview only. Authorization needs a connected account and live publishing.</p>}
      </div>}
      {!!action && (action!=="automatic" || (ready?.account && live)) && <form key={action} className="space-y-3" onSubmit={e=>{
        e.preventDefault();
        const form=new FormData(e.currentTarget);
        const extra=action==="reported_posted"?{post_url:form.get("link"),published_at:new Date(String(form.get("time"))).toISOString()}:
          action==="automatic"?{settings:youtube?ready?.settings:null,fingerprint:ready?.fingerprint,confirm_automatic:true}:{};
        if(window.confirm(action==="automatic"?"Authorize the exact preview for automatic delivery? A due plan may publish immediately.":"Save this decision to the permanent plan history?")){
          decide.mutate({state:action,reason:form.get("reason"),...extra});
        }
      }}>
        {action==="reported_posted" && <>
          <label className="block">Public post link<input required type="url" name="link" className={field} maxLength={512}/></label>
          <label className="block">Published at · device time<input type="datetime-local" name="time" className={field} required/></label>
        </>}
        <label className="block">Evidence or reason<input required name="reason" minLength={3} maxLength={500} className={field} placeholder="Record what you checked. Omit credentials."/></label>
        {action==="confirmed_unpublished" && <label className="block"><input required type="checkbox"/> I checked this account and confirmed nothing was posted.</label>}
        <button className={button} disabled={decide.isPending}>{action==="automatic"?"Authorize automatic delivery":"Save decision"}</button>
      </form>}
      {(prepare.error || decide.error) && <p role="alert" className="text-amber-200">{prepare.error?.message ?? decide.error?.message}</p>}
    </div>}
    {recent && <details className="space-y-2"><summary>Plan history · {plan.decision_history.length}</summary>
      {plan.decision_history.map(item=><div key={item.id} className="break-words border-t border-white/10 pt-2 text-xs text-zinc-300">
        <p>{new Date(item.recorded_at).toLocaleString()} · {labels[item.state]} · {item.reason}</p>
        {item.planned_at && <p>Approved account · {item.account} · {new Date(item.planned_at).toLocaleString()}</p>}
        {item.media_sha256 && <p className="break-all">Video SHA-256 · {item.media_sha256}</p>}
        {item.published_at && <p>Reported publication · {new Date(item.published_at).toLocaleString()}</p>}
        {item.settings?.privacy && <p>{item.settings.privacy} · Children’s content {item.settings.made_for_kids?"Yes":"No"} · Synthetic media {item.settings.synthetic_media?"Yes":"No"}</p>}
      </div>)}
    </details>}
  </section>;
}

function ReelsPreview({ plan }: { plan: Plan }) {
  const check = useMutation({
    mutationFn: () => apiRequest<{ checks: Record<string, boolean>; notes: string[]; media: { duration: number; fps: number; width: number; height: number } }>(
      "/distribution/plans/" + plan.id + "/reels-preview", { method: "POST" }),
  });
  const media = check.data?.media;
  return <div className="space-y-2 text-sm">
    <button className={button} disabled={check.isPending} onClick={() => check.mutate()}>
      {check.isPending ? "Inspecting…" : "Check Reels format"}
    </button>
    {check.error && <p role="alert">{check.error.message}</p>}
    {check.data && media && <div role="status">
      <p>{media.width} × {media.height} · {media.fps.toFixed(2)} fps · {media.duration.toFixed(2)} s</p>
      <ul>{Object.entries(check.data.checks).map(([label, ok]) =>
        <li key={label} className={ok ? "text-emerald-300" : "text-amber-300"}>{ok ? "Pass" : "Check required"} · {label}</li>)}</ul>
      {check.data.notes.map(note => <p key={note}>{note}</p>)}
      <p className="text-zinc-400">Local format checks only. No upload or provider approval.</p>
    </div>}
  </div>;
}

function PlatformPreflight({ plan, platform }: { plan: Plan; platform: string }) {
  const check = useMutation({
    mutationFn: () => apiRequest<{ checks: Record<string, boolean>; notes: string[]; media: { duration: number; fps: number; width: number; height: number } }>(
      "/distribution/plans/" + plan.id + "/preflight", { method: "POST" }),
  });
  const media = check.data?.media;
  return <div className="space-y-2 text-sm">
    <button className={button} disabled={check.isPending} onClick={() => check.mutate()}>
      {check.isPending ? "Inspecting…" : `Check ${platform} format`}
    </button>
    {check.error && <p role="alert">{check.error.message}</p>}
    {check.data && media && <div role="status">
      <p>{media.width} × {media.height} · {media.fps.toFixed(2)} fps · {media.duration.toFixed(2)} s</p>
      <ul>{Object.entries(check.data.checks).map(([label, ok]) =>
        <li key={label} className={ok ? "text-emerald-300" : "text-amber-300"}>{ok ? "Pass" : "Check required"} · {label}</li>)}</ul>
      {check.data.notes.map(note => <p key={note} className="text-xs text-zinc-400">{note}</p>)}
    </div>}
  </div>;
}

function StageMediaControl({plan,enabled}:{plan:Plan;enabled:boolean}) {
  const client=useQueryClient();
  const stage=useMutation({
    mutationFn:()=>apiRequest("/distribution/plans/"+plan.id+"/stage-media",{
      method:"POST",body:JSON.stringify({confirm_upload:true,expected_updated_at:plan.updated_at})}),
    retry:false,onSettled:()=>client.invalidateQueries({queryKey:["distribution"]}),
  });
  const receipt=plan.staged;
  return <div className="space-y-2 break-words text-xs text-zinc-300">
    {receipt && <p className="break-all">{receipt.needs_refresh?"Refresh required":"Upload recorded"} · {receipt.media_sha256.slice(0,12)}
      {" · "}{receipt.expires_at?"Expires "+new Date(receipt.expires_at).toLocaleString():"Public storage"}</p>}
    {!enabled?<p>External upload disabled. Requires live mode and configured storage.</p>:
      !plan.manual_blocker && <button className={button} disabled={stage.isPending} onClick={()=>{
        if(window.confirm("Upload the nominated MP4 to external storage? This may incur fees and expose a public file."))stage.mutate()
      }}>{stage.isPending?"Uploading…":receipt?"Stage again":"Upload to external storage"}</button>}
    {stage.error && <p role="alert" className="text-red-300">{stage.error.message}</p>}
  </div>;
}

function DeliveryTimeline({ planId }: { planId: string }) {
  const events = useQuery({
    queryKey: ["plan-events", planId],
    queryFn: () => apiRequest<{ events: { id: string; sequence: number; attempt: number; state: string; recorded_at: string; remote_id: string | null }[] }>(
      "/distribution/plans/" + planId + "/events"),
  });
  if (!events.data?.events.length) return null;
  return <details className="text-xs text-zinc-400">
    <summary className="cursor-pointer text-zinc-300">Delivery journal ({events.data.events.length} events)</summary>
    <ul className="mt-2 space-y-1 pl-3">
      {events.data.events.map(ev => (
        <li key={ev.id}>
          #{ev.sequence} (attempt {ev.attempt}) · {formatStatus(ev.state)} · {new Date(ev.recorded_at).toLocaleString()}
          {ev.remote_id ? ` · ${ev.remote_id}` : ""}
        </li>
      ))}
    </ul>
  </details>;
}
