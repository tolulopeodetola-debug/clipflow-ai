"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { useVideos } from "@/hooks/use-dashboard";
import { formatStatus } from "@/utils/format";

type Row = {
  id: string; platform: string | null; identity: string | null; method: string; status: string;
  row: number; creator: string | null; niche: string | null; detail: string; created_at: string;
};
const input = "min-w-0 rounded-lg border border-zinc-700 bg-zinc-950 p-2 text-sm";
const button = "rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50";

export function ImportSources() {
  const cache = useQueryClient();
  const [excel, setExcel] = useState(false);
  const submit = useMutation({
    mutationFn: (form: FormData) => {
      const body = excel ? form : JSON.stringify({
        links: String(form.get("links")).split(/\r?\n/),
        creator: form.get("creator"), niche: form.get("niche"),
      });
      return apiRequest<{rows: Row[]}>(excel ? "/sources/excel" : "/sources/links", {method:"POST", body});
    },
    onSuccess: () => cache.invalidateQueries({queryKey:["registry"]}),
  });
  return <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-6">
    <h2 className="text-lg font-semibold">Register external sources</h2>
    <p className="text-sm text-zinc-400">Save references to Drive and social videos. Registration saves links only. Import authorized Drive files separately. Link authorized uploads in the registry below.</p>
    <div className="flex gap-2">{["Paste links","Excel"].map((label, index) =>
      <button key={label} disabled={submit.isPending} aria-pressed={excel === !!index}
        className={excel === !!index ? button : input} onClick={() => {setExcel(!!index); submit.reset();}}>{label}</button>)}</div>
    <form className="grid gap-3" onSubmit={e => {e.preventDefault(); submit.mutate(new FormData(e.currentTarget));}}>
      {excel ? <>
        <label className="text-sm">First worksheet · A URL, B creator, C niche. Up to 500 rows, 2 MB. Use text cells.</label>
        <input className={input} required type="file" aria-label="Excel workbook" name="file" accept=".xlsx"/>
      </> : <>
        <textarea rows={3} required name="links" aria-label="Source links" className={input} placeholder="One HTTPS link per line"/>
        <div className="grid grid-cols-2 gap-2">
          <input className={input} name="creator" aria-label="Creator" placeholder="Creator" maxLength={200}/>
          <input className={input} name="niche" aria-label="Niche" placeholder="Niche" maxLength={200}/>
        </div>
      </>}
      <button className={button} disabled={submit.isPending}>{submit.isPending ? "Checking…" : "Register sources"}</button>
    </form>
    {submit.error && <p role="alert" className="text-red-300">{submit.error.message}</p>}
    {submit.data && <div role="status" className="max-h-40 overflow-auto text-sm">
      {submit.data.rows.map(row => <p key={row.id}>Row {row.row} · {formatStatus(row.status)} · {row.detail}</p>)}
    </div>}
  </section>;
}

export function Registry() {
  const videos = useVideos();
  const cache = useQueryClient();
  const [page, setPage] = useState(1);
  const [creator, setCreator] = useState("");
  const [niche, setNiche] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const list = useQuery({
    queryKey:["registry", page, creator, niche, start, end],
    queryFn:({signal}) => apiRequest<{rows:Row[]; total:number}>("/sources?" +
      new URLSearchParams({page:String(page), creator, niche,
        ...(start ? {registered_from:start} : {}), ...(end ? {registered_to:end} : {})}), {signal}),
  });
  const drive = useQuery({
    queryKey:["drive-status"],
    queryFn:({signal}) => apiRequest<{configured:boolean}>("/sources/drive", {signal}),
  });
  const download = useMutation({
    retry:false,
    mutationFn:(id:string) => apiRequest("/sources/" + id + "/drive", {
      method:"POST", body:JSON.stringify({authorized:true}),
    }),
    onSuccess:() => Promise.all(["registry","videos","inventory","refill"].map(key =>
      cache.invalidateQueries({queryKey:[key]}))),
  });
  const attach = useMutation({
    mutationFn:({id, video}:{id:string; video:string}) =>
      apiRequest("/sources/" + id + "/video/" + video, {method:"PUT"}),
    onSuccess:() => cache.invalidateQueries({queryKey:["registry"]}),
  });
  return <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
    <div className="flex flex-wrap items-center gap-3">
      <h2 className="mr-auto font-semibold">Source registry</h2>
      <input className={input} aria-label="Filter by creator" placeholder="Filter by creator" value={creator} onChange={e => {setPage(1);setCreator(e.target.value);}}/>
      <input className={input} aria-label="Filter by niche" placeholder="Filter by niche" value={niche} onChange={e => {setPage(1);setNiche(e.target.value);}}/>
    </div>
    <div className="flex flex-wrap items-center gap-3 text-sm text-zinc-300">
      <label>Registered from (UTC) <input type="date" className={input} max={end || undefined}
        value={start} onChange={e=>{setPage(1); setStart(e.target.value);}}/></label>
      <label>Through (UTC) <input type="date" className={input} min={start || undefined}
        value={end} onChange={e=>{setPage(1); setEnd(e.target.value);}}/></label>
      {(creator || niche || start || end) && <button className="text-indigo-300" onClick={()=>{
        setPage(1); setStart(""); setEnd(""); setCreator(""); setNiche("");
      }}>Clear filters</button>}
    </div>
    {attach.error && <p role="alert">{attach.error.message}</p>}
    {list.error ? <p role="alert">{list.error.message}</p> : !list.data ? <p>Loading…</p> : <>
      {!list.data.total && <p className="text-sm text-zinc-400">No matching registrations.</p>}
      {list.data.rows.map(row => <article key={row.id} className="space-y-2 border-t border-zinc-800 pt-3 text-sm">
        <p className="break-all">{row.identity ?? "Invalid reference"} · <span className="text-indigo-300">{formatStatus(row.status)}</span></p>
        <p className="text-zinc-400">{[row.creator, row.niche, formatStatus(row.method) + " row " + row.row, new Date(row.created_at).toLocaleString(),row.platform === "drive" && row.status === "blocked" ? "Awaiting authorized media" : row.detail].filter(Boolean).join(" · ")}</p>
        {row.platform === "drive" && row.status === "blocked" && <div>
          {drive.data?.configured ? <button className={button} disabled={download.isPending || attach.isPending}
            onClick={() => {
              if (window.confirm("I have permission to download this file using the configured Drive account and use its quota. Publishing requires separate rights.")) download.mutate(row.id);
            }}>{download.variables !== row.id ? "Import from Drive" : download.isPending ? "Importing…" : "Retry Drive import"}</button>
            : <span>{drive.isPending ? "Checking Drive configuration…" : "Drive unavailable. Link an authorized upload below or configure server access."}</span>}
          {download.variables === row.id && download.error && <p role="alert">{download.error.message}</p>}
        </div>}
        {row.status === "blocked" && !!videos.data?.videos.length && <form className="flex flex-wrap gap-2" onSubmit={e => {
          e.preventDefault();
          const video = String(new FormData(e.currentTarget).get("video"));
          if (window.confirm("Confirm that the upload matches this source. This does not grant permission to publish.")) attach.mutate({id:row.id,video});
        }}>
          <select name="video" className={input + " max-w-full"} required defaultValue="" aria-label="Matching local upload">
            <option value="" disabled>Select matching upload</option>
            {videos.data.videos.map(v => <option key={v.video_id} value={v.video_id}>{v.original_filename}</option>)}
          </select>
          <button className={button} disabled={attach.isPending || download.isPending}>Link upload</button>
        </form>}
      </article>)}
      <div className="flex items-center justify-end gap-3 text-sm">
        <button className={button} disabled={page===1} onClick={()=>setPage(page-1)}>Previous</button>Page {page}
        <button className={button} disabled={page*20>=list.data.total} onClick={()=>setPage(page+1)}>Next</button>
      </div>
    </>}
  </section>;
}

type SimilarityResult = {
  compared:number; unchecked:number;
  matches:{video_id:string; name:string; reason:"exact"|"visual"}[];
};

export function Similarity({id}:{id:string}) {
  const check = useMutation({
    mutationFn:() => apiRequest<SimilarityResult>("/sources/" + id + "/similarity", {method:"POST"}),
    retry:false,
  });
  return <div className="space-y-2 text-sm">
    <button className={input} disabled={check.isPending} onClick={() => check.mutate()}>
      {check.isPending ? "Comparing…" : "Check for duplicates"}
    </button>
    {check.error && <p role="alert">{check.error.message}</p>}
    {check.data && <div role="status" className="break-words text-zinc-300">
      {check.data.matches.map(m => <p key={m.video_id}>{m.reason === "exact" ? "Same upload checksum" : "Possible visual match"} · {m.name}</p>)}
      <p>{check.data.matches.length} flagged · {check.data.compared} visual comparisons · {check.data.unchecked} unchecked</p>
      <p>Checks registered hashes and samples up to eight recent videos. Review manually before reuse.</p>
    </div>}
  </div>;
}
