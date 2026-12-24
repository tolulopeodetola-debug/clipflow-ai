"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";

type Video = {
  id: string;
  title: string;
  creator: string;
  published_at: string;
  views: number | null;
  registered: boolean;
};
type Search = {
  channels: { id: string; title: string }[];
  videos: Video[];
  retrieved_at: string;
  order: "date" | "viewCount";
};

const field = "mt-1 w-full min-w-0 rounded-lg border border-zinc-700 bg-zinc-950 p-2";
const button = "rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50";

function Result({ video }: { video: Video }) {
  const cache = useQueryClient();
  const url = "https://www.youtube.com/watch?v=" + video.id;
  const save = useMutation({
    mutationFn: () => apiRequest<{ rows: {status: string}[] }>("/sources/links", {
      method: "POST",
      body: JSON.stringify({ links: [url], creator: video.creator }),
    }),
    onSuccess: () => cache.invalidateQueries({ queryKey: ["registry"] }),
  });
  const saved = video.registered || ["blocked", "duplicate"].includes(save.data?.rows[0]?.status ?? "");
  return <li className="flex flex-wrap items-center justify-between gap-4 border-t border-zinc-800 py-4">
    <div className="min-w-0 flex-1 basis-60">
      <a className="break-words font-medium hover:underline" href={url} target="_blank" rel="noreferrer">
        {video.title}
      </a>
      <p className="mt-1 text-xs text-zinc-400">
        {video.creator} · {new Date(video.published_at).toLocaleDateString()} · {video.views === null ? "Views unavailable" : video.views.toLocaleString() + " views"}
      </p>
    </div>
    <button disabled={saved || save.isPending} onClick={() => save.mutate()} className={button}>
      {saved ? "Registered" : save.isPending ? "Saving…" : "Register link"}
    </button>
    {(save.error || save.data?.rows[0]?.status === "invalid") &&
      <p role="alert" className="text-red-300">{save.error?.message ?? "Could not register this reference."}</p>}
  </li>;
}

export function YouTubeSearch() {
  const status = useQuery({
    queryKey: ["youtube-status"],
    queryFn: () => apiRequest<{ configured: boolean }>("/sources/youtube"),
  });
  const [creator, setCreator] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [order, setOrder] = useState("date");
  const [consent, setConsent] = useState(false);
  const lookup = useMutation({
    retry: false,
    mutationFn: (reference: string) => apiRequest<Search>("/sources/youtube/search", {
      method: "POST",
      body: JSON.stringify({
        creator: reference, order, start: start || null, end: end || null, use_quota: consent,
      }),
    }),
    onSettled: () => setConsent(false),
  });
  const result = lookup.data;
  return <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5 text-sm">
    <h2 className="text-base font-semibold">Find YouTube videos</h2>
    {status.isPending ? <p>Checking configuration…</p> : status.error ? <p role="alert">{status.error.message}</p> :
      !status.data.configured ? <p className="text-zinc-400">YouTube search is off. Enable the server-side discovery setting and API key to search public videos. You can still register links in Sources.</p> :
      <>
        <form className="space-y-4" onSubmit={e => {
          e.preventDefault();
          if (consent && !lookup.isPending) lookup.mutate(creator.trim());
        }}>
          <fieldset disabled={lookup.isPending} className="grid min-w-0 gap-3 md:grid-cols-2">
            <label>Creator, @handle or channel URL
              <input className={field} required maxLength={200} value={creator}
                onChange={e => {setCreator(e.target.value); lookup.reset();}}/>
            </label>
            <label>Order by
              <select className={field} value={order} onChange={e => setOrder(e.target.value)}>
                <option value="date">Newest first</option>
                <option value="viewCount">Most views first</option>
              </select>
            </label>
            <label>Published from (UTC)
              <input className={field} type="date" max={end || undefined} value={start} onChange={e => setStart(e.target.value)}/>
            </label>
            <label>Published through (UTC)
              <input className={field} type="date" min={start || undefined} value={end} onChange={e => setEnd(e.target.value)}/>
            </label>
          </fieldset>
          <label className="block"><input type="checkbox" checked={consent} disabled={lookup.isPending}
            onChange={e => setConsent(e.target.checked)}/> Use YouTube API quota for this lookup (up to three requests).</label>
          <button className={button} disabled={!creator.trim() || !consent || lookup.isPending}>
            {lookup.isPending ? "Searching…" : "Search YouTube"}
          </button>
        </form>
        {lookup.error && <p role="alert" className="text-red-300">{lookup.error.message}</p>}
        {result && <div className="space-y-3" aria-live="polite">
          {result.channels.length > 0 ? <>
            <p>Choose a channel to fill in its ID, then confirm the next search.</p>
            {result.channels.map(channel => <button key={channel.id} className="block break-all text-left text-indigo-300 hover:underline"
              onClick={() => {setCreator(channel.id); lookup.reset();}}>
              {channel.title} · {channel.id}
            </button>)}
          </> : result.videos.length ? <>
            <p className="text-zinc-400">Public metadata retrieved {new Date(result.retrieved_at).toLocaleString()} · {result.order === "date" ? "Newest first" : "Most views first"} · Up to 20 results</p>
            <p>Registration saves a reference only. Verify rights and supply an authorized copy before use.</p>
            <ul>{result.videos.map(video => <Result key={video.id} video={video}/>)}</ul>
          </> : <p>No public matches found for this search.</p>}
        </div>}
      </>}
  </section>;
}
