"use client";

import Link from "next/link";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { appConfig } from "@/config/app";
import { getActiveProfileSlug } from "@/lib/profile-store";
import { formatStatus } from "@/utils/format";

type Result = {row:number; status:string; detail?:string; total?:number; video_id?:string; job_id?:string};
const field = "min-w-0 w-full rounded-lg border border-zinc-700 bg-zinc-950 p-2 text-sm";
const button = "rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50";

function splitLinks(raw: string): string[] {
  const out: string[] = [];
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (trimmed.includes("\t")) {
      out.push(trimmed);
      continue;
    }
    for (const part of trimmed.split(",")) {
      const clean = part.trim();
      if (clean) out.push(clean);
    }
  }
  return out;
}

async function acquire(body: FormData, receive: (result: Result) => void) {
  const response = await fetch(appConfig.apiBaseUrl.replace(/\/$/, "") + "/sources/acquire", {
    method: "POST",
    headers: {
      "X-ClipFlow-Import": "authorized",
      "X-ClipFlow-Profile": getActiveProfileSlug(),
    },
    body,
    cache: "no-store",
  });
  if (!response.ok || !response.body) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === "string" ? error.detail : "Import unavailable. Check the backend.");
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let complete = 0;
  let total = 0;
  while (true) {
    const {value, done} = await reader.read();
    if (done) break;
    buffer += value;
    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      if (!line.trim()) continue;
      const result: Result = JSON.parse(line);
      total = result.total ?? 0;
      complete++;
      receive(result);
    }
  }
  if (!complete || complete !== total || buffer.trim()) throw new Error("Import interrupted. Check saved rows and retry.");
}

export function ImportSources() {
  const cache = useQueryClient();
  const [excel, setExcel] = useState(false);
  const [rows, setRows] = useState<Result[]>([]);
  const [links, setLinks] = useState("");
  const [authorized, setAuthorized] = useState(false);
  const [youtubeApproved, setYoutubeApproved] = useState(false);
  const [autoRights, setAutoRights] = useState(false);
  const [queue, setQueue] = useState(true);
  const submit = useMutation({
    retry: false,
    mutationFn: async (form: FormData) => {
      setRows([]);
      const parsed = splitLinks(links);
      if (authorized) {
        if (!excel) {
          if (parsed.length === 1 && form.get("media")) {
            form.set("links", parsed[0] + "\t" + String(form.get("media")).trim());
          } else {
            form.set("links", parsed.join("\n"));
          }
        }
        form.delete("media");
        form.set("queue", String(queue));
        form.set("youtube_approved", String(youtubeApproved));
        form.set("auto_rights", String(autoRights));
        await acquire(form, result => setRows(prev => [...prev, result]));
      } else {
        const body = excel ? form : JSON.stringify({links: parsed, creator: form.get("creator"), niche: form.get("niche")});
        const result = await apiRequest<{rows:Result[]}>(excel ? "/sources/excel" : "/sources/links", {method:"POST",body});
        setRows(result.rows);
      }
    },
    onSettled: async () => {
      setAuthorized(false);
      setYoutubeApproved(false);
      setAutoRights(false);
      await Promise.all(["registry","videos","jobs","inventory","refill","auto-sourcing"].map(key => cache.invalidateQueries({queryKey:[key]})));
    },
  });
  const parsedLinks = splitLinks(links);
  const single = parsedLinks.length === 1;
  const youtubeId = single
    ? parsedLinks[0].match(/^https:\/\/(?:(?:www\.|m\.)?youtube\.com\/(?:watch\?(?:[^\s#]*&)?v=|shorts\/|live\/|embed\/)|youtu\.be\/)([a-zA-Z0-9_-]{11})(?:[?&#][^\s]*)?$/)?.[1]
    : undefined;

  return <section className="min-w-0 space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-6">
    <h2 className="text-lg font-semibold">Import videos or save references</h2>
    <p className="text-sm text-zinc-400">
      Paste a single YouTube/video URL, multiple <strong>comma-separated</strong> or line-separated URLs, or upload an <strong>Excel (.xlsx)</strong> workbook to retrieve videos and queue them for clipping.
    </p>
    <div className="flex gap-2">{["Paste links","Excel (.xlsx)"].map((label, index) =>
      <button key={label} type="button" disabled={submit.isPending} aria-pressed={excel === !!index}
        className={excel === !!index ? button : "rounded-lg border border-zinc-700 px-3 py-2 text-sm hover:bg-zinc-800"}
        onClick={() => {setExcel(!!index); setRows([]); setAuthorized(false); setYoutubeApproved(false); setAutoRights(false); submit.reset();}}>{label}</button>)}</div>
    <form onSubmit={e => {
      e.preventDefault();
      const form = new FormData(e.currentTarget);
      if (authorized && excel && !window.confirm("Import every eligible row from this workbook? Up to 2 GB per video.")) return;
      submit.mutate(form);
    }}>
      <fieldset disabled={submit.isPending} className="grid min-w-0 gap-3 text-sm" onChange={e => {
        if (e.target.getAttribute("name")) { setAuthorized(false); setYoutubeApproved(false); }
      }}>
        {excel ? <>
          <p>First worksheet, up to 500 rows and 2 MB. Use plain text cells (comma-separated links in Column A are also supported).</p>
          <p className="text-zinc-400">A · Source URL &nbsp; B · Creator &nbsp; C · Niche &nbsp; D · Optional File URL</p>
          <a className="text-indigo-300 underline" href="/clipflow-sources.xlsx" download>Download Excel template</a>
          <input className={field} required type="file" aria-label="Excel workbook" name="file" accept=".xlsx"/>
        </> : <>
          <textarea rows={3} required name="links" aria-label="Source links" className={field}
            value={links} onChange={e=>setLinks(e.target.value)}
            placeholder="Paste one or more HTTPS links (comma-separated or one per line)"/>
          {parsedLinks.length > 1 && (
            <p className="text-xs text-indigo-300">{parsedLinks.length} links detected (supports comma-separated or line-separated URLs).</p>
          )}
          {youtubeId && <p className="text-xs text-indigo-200">Detected YouTube ID <strong>{youtubeId}</strong>. Check direct YouTube retrieval below to download automatically, or drop {youtubeId}.mp4 in Movies/ClipFlow Originals.</p>}
          {single && <label className="block text-xs text-zinc-300">Optional direct file URL (leave blank for YouTube download)
            <input name="media" type="url" className={field + " mt-1"} placeholder="https://example.com/original.mp4"/>
          </label>}
          <div className="grid grid-cols-2 gap-2">
            <input className={field} name="creator" aria-label="Creator" placeholder="Creator / Channel (optional)" maxLength={200}/>
            <input className={field} name="niche" aria-label="Niche" placeholder="Niche (optional)" maxLength={200}/>
          </div>
        </>}
        <label className="flex items-start gap-2"><input className="mt-1" type="checkbox" checked={authorized} onChange={e=>setAuthorized(e.target.checked)}/> <span>I have permission to retrieve these video files.</span></label>
        {authorized && <>
          <label className="flex items-start gap-2"><input className="mt-1" type="checkbox" checked={youtubeApproved} onChange={e=>setYoutubeApproved(e.target.checked)}/> <span>Retrieve YouTube links directly (I confirm rights/owner permission for these YouTube videos).</span></label>
          <label className="flex items-start gap-2"><input className="mt-1" type="checkbox" checked={queue} onChange={e=>setQueue(e.target.checked)}/> <span>Queue new imports for local clipping (up to 5 clips each).</span></label>
          <label className="flex items-start gap-2"><input className="mt-1" type="checkbox" checked={autoRights} onChange={e=>setAutoRights(e.target.checked)}/> <span>Record creator permission rights on imported videos (unlocks Autopilot &amp; Publishing).</span></label>
        </>}
        <button className={button}>{submit.isPending ? "Retrieving & importing…" : !authorized ? "Register references only" : queue ? "Retrieve videos & queue clips" : "Retrieve videos"}</button>
        <p className="text-xs text-zinc-400">Keep this tab open during download. Publishing still requires review/nomination and scheduling.</p>
      </fieldset>
    </form>
    {submit.error && <p role="alert" className="text-red-300">{submit.error.message}</p>}
    {!!rows.length && <div role="status" className="space-y-2 rounded-lg border border-zinc-800 bg-zinc-950 p-3 text-sm">
      <p className="font-medium">{rows.length} of {rows[0].total ?? rows.length} rows processed · {rows.filter(r=>r.status==="queued").length} queued for clipping</p>
      <div className="max-h-48 space-y-1 overflow-auto text-xs text-zinc-300">{rows.map((row,i) =>
        <p key={i}>Row {row.row} · <span className="text-indigo-300">{formatStatus(row.status)}</span> {row.detail}</p>)}</div>
      <Link href="/processing" className="inline-block text-indigo-300 underline">View processing queue →</Link>
    </div>}
  </section>;
}

export function SavedYouTubeImport({videoId}: {videoId: string}) {
  const cache = useQueryClient();
  const [queue, setQueue] = useState(true);
  const [youtubeApproved, setYoutubeApproved] = useState(true);
  const [autoRights, setAutoRights] = useState(true);
  const retry = useMutation({
    retry: false,
    mutationFn: async () => {
      const form = new FormData();
      form.set("links", "https://www.youtube.com/watch?v=" + videoId);
      form.set("queue", String(queue));
      form.set("youtube_approved", String(youtubeApproved));
      form.set("auto_rights", String(autoRights));
      let detail = "";
      await acquire(form, row => { detail = `${formatStatus(row.status)}${row.detail ? " · " + row.detail : ""}`; });
      return detail;
    },
    onSettled: () => Promise.all(["registry","videos","jobs","inventory","refill","auto-sourcing"].map(key =>
      cache.invalidateQueries({queryKey:[key]}))),
  });
  return <div className="space-y-2 rounded-lg border border-zinc-800 bg-zinc-950 p-3">
    <p className="text-xs text-zinc-300">Retrieve YouTube video <strong>{videoId}</strong> directly or match <strong>{videoId}.mp4</strong> in Movies/ClipFlow Originals.</p>
    <div className="flex flex-wrap items-center gap-3 text-xs">
      <button type="button" className={button} disabled={retry.isPending} onClick={() => {
        if (window.confirm("Confirm permission to retrieve this YouTube video and queue local processing.")) retry.mutate();
      }}>{retry.isPending ? "Retrieving…" : "Retrieve video"}</button>
      <label className="flex items-center gap-1"><input type="checkbox" checked={youtubeApproved} disabled={retry.isPending}
        onChange={event => setYoutubeApproved(event.target.checked)}/> Direct YouTube download</label>
      <label className="flex items-center gap-1"><input type="checkbox" checked={queue} disabled={retry.isPending}
        onChange={event => setQueue(event.target.checked)}/> Queue clipping</label>
      <label className="flex items-center gap-1"><input type="checkbox" checked={autoRights} disabled={retry.isPending}
        onChange={event => setAutoRights(event.target.checked)}/> Record rights</label>
    </div>
    {retry.error && <p role="alert" className="text-xs text-red-300">{retry.error.message}</p>}
    {retry.data && <p role="status" className="text-xs text-emerald-300">{retry.data}</p>}
  </div>;
}
