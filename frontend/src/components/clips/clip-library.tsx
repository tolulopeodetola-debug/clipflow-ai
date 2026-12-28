"use client";

import { ClipScoringPanel } from "./clip-scoring-panel";

import { useCallback, useEffect, useState } from "react";
import { ReviewContext } from "./review-context";
import Link from "next/link";
import { apiRequest } from "@/lib/api/client";

import { ClipMetadataEditor } from "./clip-metadata-editor";

import { ClipQualityDetails } from "./clip-quality-details";

import { ClipReviewPanel } from "./clip-review-panel";
import { ClipDeliveryPanel } from "./clip-delivery-panel";

import { useQuery } from "@tanstack/react-query";

import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Film,
  Play,
  RefreshCw,
  Search,
  X,
} from "lucide-react";

import {
  type Clip,
  getClips,
  getClipStats,
  getPreviewUrl, posterUrl,
} from "./clip-api";

const noClips: Clip[] = [];
const panel =
  "rounded-xl border border-zinc-800 bg-zinc-900/70";

const control =
  "rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-500";

function formatDuration(seconds: number) {
  const rounded = Math.round(seconds);

  const minutes = Math.floor(rounded / 60);

  const remainder = rounded % 60;

  return `${minutes}:${String(remainder).padStart(2, "0")}`;
}

function formatStatus(status: string) {
  return status
    .replaceAll("_", " ")
    .replace(/^./, (letter) => letter.toUpperCase());
}

function statusColor(status: string) {
  switch (status) {
    case "approved":
    case "passed":
      return "bg-emerald-500/10 text-emerald-400";

    case "pending_review":
    case "passed_with_warnings":
      return "bg-amber-500/10 text-amber-400";

    case "rejected":
    case "failed":
      return "bg-red-500/10 text-red-400";

    default:
      return "bg-zinc-800 text-zinc-400";
  }
}

function StatusBadge({
  status,
}: {
  status: string;
}) {
  return (
    <span
      className={`rounded-full px-2.5 py-1 text-xs ${statusColor(status)}`}
    >
      {formatStatus(status)}
    </span>
  );
}

function ClipCard({
  clip,
  onPreview,
}: {
  clip: Clip;
  onPreview: () => void;
}) {
  const score = Math.max(
    0,
    Math.min(100, clip.engagement_score),
  );

  return (
    <article className={`${panel} overflow-hidden`}>

      <button
        type="button"
        onClick={onPreview}
        disabled={!clip.preview_url}
        className="relative flex aspect-[4/5] w-full items-center justify-center bg-zinc-950 disabled:cursor-not-allowed"
        aria-label={`Preview ${clip.title}`}
      >
        {clip.preview_url && <video aria-hidden muted playsInline preload="none" poster={posterUrl(clip)} className="absolute inset-0 size-full object-cover opacity-70"/>}
        <div className="absolute left-3 top-3">
          <StatusBadge status={clip.quality_status} />
        </div>

        <div className="relative flex flex-col items-center gap-3 rounded-xl bg-black/60 p-2">
          <div className="rounded-full bg-indigo-500/15 p-5 text-indigo-400">
            <Play size={28} />
          </div>

          <span className="text-xs text-zinc-400">
            {clip.preview_url
              ? "Preview clip"
              : "Preview unavailable"}
          </span>
        </div>

        <span className="absolute bottom-3 right-3 rounded bg-black/80 px-2 py-1 text-xs">
          {formatDuration(clip.duration_seconds)}
        </span>
      </button>

      <div className="space-y-4 p-4">

        <div>
          <h3 className="line-clamp-2 min-h-10 text-sm font-semibold">
            {clip.title}
          </h3>

          <p
            className="mt-1 truncate text-xs text-zinc-400"
            title={clip.source_filename}
          >
            {clip.source_filename}
          </p>
        </div>

        <div>
          <div className="mb-2 flex items-center justify-between text-xs">
            <span className="text-zinc-400">
              Engagement score
            </span>

            <span className="font-semibold text-indigo-400">
              {score}/100
            </span>
          </div>

          <div className="h-1.5 overflow-hidden rounded-full bg-zinc-800">
            <div
              className="h-full rounded-full bg-indigo-500"
              style={{ width: `${score}%` }}
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <StatusBadge status={clip.review_status} />

          <span className="text-xs text-zinc-400">
            {clip.width} × {clip.height}
          </span>
        </div>

        <button
          type="button"
          onClick={onPreview}
          disabled={!clip.preview_url}
          className="flex w-full items-center justify-center gap-2 rounded-lg border border-zinc-700 py-2.5 text-sm hover:bg-zinc-800 disabled:opacity-40"
        >
          <Play size={15} />
          Preview clip
        </button>

      </div>
    </article>
  );
}

function ClipPreview({
  clip,
  onClose,
  onUpdated, choose,
}: {
  clip: Clip;
  onClose: () => void;
  choose: (id: string) => void;
  onUpdated: (clip: Clip) => void;
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-label="Clip preview"
        className="max-h-[92dvh] w-full max-w-5xl overflow-y-auto rounded-2xl border border-zinc-800 bg-zinc-950 p-4 pb-32 sm:p-6 sm:pb-32"
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => {
          if (event.key === "Escape") onClose();
        }}
      >
        <div className="mb-5 flex items-start justify-between gap-4">

          <div>
            <h2 className="text-lg font-semibold">
              {clip.title}
            </h2>

            <p className="mt-1 text-sm text-zinc-400">
              {formatDuration(clip.duration_seconds)} · {clip.quality_status.replaceAll("_", " ")}
            </p>
          </div>

          <button
            type="button"
            autoFocus
            onClick={onClose}
            aria-label="Close preview"
            className="rounded-lg p-2 text-zinc-400 hover:bg-zinc-800"
          >
            <X size={20} />
          </button>

        </div>

        <div className="grid gap-6 md:grid-cols-2">

          <div className="flex justify-center rounded-xl bg-black md:sticky md:top-0 md:self-start">

            <video
              id={"player-"+clip.clip_id}
              src={getPreviewUrl(clip)}
              poster={posterUrl(clip)}
              controls
              playsInline
              preload="metadata"
              className="max-h-[65vh] w-full rounded-xl object-contain"
            />

          </div>

          <div className="space-y-5">

            <ReviewContext key={clip.clip_id} clip={clip} choose={choose}/>
            <ClipReviewPanel dialog key={clip.clip_id} clip={clip} onUpdated={onUpdated}/>
            {[
              ["Export checks and download", <ClipDeliveryPanel key="delivery" clip={clip}/>],
              ["Quality report", <ClipQualityDetails key="quality" clipId={clip.clip_id}/>],
              ["Scoring evidence", <ClipScoringPanel key="score" clipId={clip.clip_id}/>],
              ["Title and description", <ClipMetadataEditor key={clip.clip_id+":"+ clip.title} clip={clip} onUpdated={onUpdated}/>],
            ].map(([name, content]) => <details key={String(name)} className={panel + " p-4 text-sm"}>
              <summary className="font-medium text-zinc-200">{name}</summary><div className="mt-3">{content}</div>
            </details>)}

            <div className="flex flex-wrap gap-2">
              <StatusBadge status={clip.quality_status} />
              <StatusBadge status={clip.review_status} />
            </div>

            <div>
              <h3 className="mb-2 text-sm font-semibold">
                Description
              </h3>

              <p className="text-sm leading-relaxed text-zinc-400">
                {clip.description || "No description available."}
              </p>
            </div>

            <div>
              <h3 className="mb-2 text-sm font-semibold">
                Hashtags
              </h3>

              <div className="flex flex-wrap gap-2">
                {clip.hashtags.length > 0 ? (
                  clip.hashtags.map((hashtag) => (
                    <span
                      key={hashtag}
                      className="rounded-lg bg-indigo-500/10 px-2 py-1 text-xs text-indigo-400"
                    >
                      {hashtag}
                    </span>
                  ))
                ) : (
                  <p className="text-sm text-zinc-400">
                    No hashtags added.
                  </p>
                )}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">

              {[
                ["Duration", formatDuration(clip.duration_seconds)],
                ["Resolution", `${clip.width} × ${clip.height}`],
                ["File size", `${(clip.file_size_bytes / 1_000_000).toFixed(2)} MB`],
                ["Version", String(clip.version)],
              ].map(([label, value]) => (
                <div
                  key={label}
                  className="rounded-lg border border-zinc-800 p-3"
                >
                  <p className="text-xs text-zinc-400">
                    {label}
                  </p>

                  <p className="mt-1 text-sm font-medium">
                    {value}
                  </p>
                </div>
              ))}

            </div>
          </div>
        </div>
      </section>
    </div>
  );
}

interface ClipLibraryProps {
  initialClip?: string;
  mode?: "library" | "review";
}

export function ClipLibrary({
  mode = "library", initialClip,
}: ClipLibraryProps) {

  const isReviewQueue = mode === "review";

  const defaultReviewStatus = isReviewQueue
    ? "pending_review"
    : "";

  const defaultSort = isReviewQueue
    ? "highest_score"
    : "newest";

  const [search, setSearch] = useState("");

  const [reviewStatus, setReviewStatus] =
    useState(defaultReviewStatus);

  const [qualityStatus, setQualityStatus] = useState("");

  const [sortBy, setSortBy] =
    useState(defaultSort);

  const [requestedPage, requestPage] = useState(1);


  const [inspect, setInspect] = useState(!isReviewQueue ? initialClip : undefined);
  const detail = useQuery({
    queryKey: ["clip-details", inspect],
    queryFn: ({signal}) => apiRequest<Clip>("/clips/" + inspect, {signal}),
    enabled: !!inspect, retry: false, refetchInterval: 10000,
  });
  const previewClip = inspect && !detail.isError ? detail.data : undefined;

  const [focus, setFocus] = useState(initialClip);
  const [failedPreview, setFailedPreview] = useState<string>();
  const pageSize = 12;

  const params = new URLSearchParams({
    page: String(requestedPage),
    page_size: String(pageSize),
    sort_by: sortBy,
  });

  if (search.trim()) {
    params.set("search", search.trim());
  }

  if (isReviewQueue) {
    params.set("view", "review");
    if (focus) params.set("focus", focus);
  } else if (reviewStatus) {
    params.set("review_status", reviewStatus);
  }

  if (qualityStatus) {
    params.set("quality_status", qualityStatus);
  }

  const clipsQuery = useQuery({
    queryKey: ["clip-library", params.toString()],
    queryFn: ({ signal }) => getClips(params, signal),
    refetchInterval: 10000,
  });

  const statsQuery = useQuery({
    queryKey: ["clip-library-stats"],
    queryFn: ({ signal }) => getClipStats(signal),
    refetchInterval: 10000,
  });

  const stats = statsQuery.data;

  const clips = clipsQuery.data?.clips ?? noClips;

  const [fromEnd, setFromEnd] = useState(false);
  const focused = clips.find(c => c.clip_id === focus);
  const missingFocus = Boolean(isReviewQueue && focus && !focused);
  const current = focused ?? clips[fromEnd ? clips.length - 1 : 0];
  const page = clipsQuery.data?.page ?? requestedPage;
  const totalPages = clipsQuery.data?.total_pages ?? 0;
  const setPage = useCallback((next: number, last = false) => {
    setFocus(undefined);
    setFromEnd(last);
    requestPage(next);
  }, []);
  const navigateClip = useCallback((step: number) => {
    const target = clips.indexOf(current) + step;
    if (target < 0) setPage(page > 1 ? page - 1 : totalPages, true);
    else if (target >= clips.length) setPage(page < totalPages ? page + 1 : 1);
    else setFocus(clips[target].clip_id);
  }, [clips, current, page, totalPages, setPage]);
  const currentId = current?.clip_id;
  // Pin the first selection before showing it. A new render can reorder the next poll.
  if (isReviewQueue && !focus && currentId) setFocus(currentId);
  useEffect(() => {
    if (!isReviewQueue || !clipsQuery.data || missingFocus) return;
    const url = new URL(window.location.href);
    if (currentId) url.searchParams.set("clip", currentId);
    else url.searchParams.delete("clip");
    if (url.href !== window.location.href) window.history.replaceState(null, "", url);
  }, [currentId, isReviewQueue, clipsQuery.data, missingFocus]);
  useEffect(() => {
    if (!isReviewQueue || !current || missingFocus) return;
    function navigate(e: KeyboardEvent) {
      if (e.defaultPrevented || e.repeat || e.altKey || e.metaKey || e.ctrlKey ||
          (e.target instanceof HTMLElement && e.target.closest("input,textarea,select,video,[contenteditable]"))) return;
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        navigateClip(e.key === "ArrowLeft" ? -1 : 1);
      }
    }
    window.addEventListener("keydown", navigate);
    return () => window.removeEventListener("keydown", navigate);
  }, [isReviewQueue, current, navigateClip, missingFocus]);

  const refreshing =
    clipsQuery.isFetching || statsQuery.isFetching;

  function refresh() {
    void clipsQuery.refetch();
    void statsQuery.refetch();
  }

  function clearFilters() {
    setSearch("");
    setReviewStatus(defaultReviewStatus);
    setQualityStatus("");
    setSortBy(defaultSort);
    setPage(1);
  }

  return (
    <div className={isReviewQueue ? "review-workspace space-y-3 pb-28" : "space-y-5"}>

      <div className="flex items-center justify-between gap-3">

        <div>
          <h1 className="text-3xl font-semibold tracking-tight">
            {isReviewQueue
              ? "Review queue"
              : "Clip library"}
          </h1>

          <p className="mt-2 hidden text-sm text-zinc-400 sm:block">
            {isReviewQueue
              ? "← → Navigate · Alt+A Approve · Alt+R Reject · Decisions stay internal."
              : "Manage your AI-generated short-form content."}
          </p>
        </div>

        <button
          type="button"
          onClick={refresh}
          disabled={refreshing}
          className="flex items-center gap-2 rounded-lg border border-zinc-700 px-4 py-2.5 text-sm hover:bg-zinc-800 disabled:opacity-50"
        >
          <RefreshCw
            size={16}
            className={refreshing ? "animate-spin" : ""}
          />
          <span className="sr-only sm:not-sr-only">Refresh</span>
        </button>

      </div>

      {!isReviewQueue && <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">

        {[
          {
            label: "Total clips",
            value: stats?.total_clips,
            icon: Film,
          },
          {
            label: "Pending review",
            value: stats?.review_status.pending_review,
            icon: Clock,
          },
          {
            label: "Approved",
            value: stats?.review_status.approved,
            icon: CheckCircle2,
          },
          {
            label: "Quality passed",
            value: stats?.quality_status.passed,
            icon: CheckCircle2,
          },
        ].map(({ label, value, icon: Icon }) => (
          <div key={label} className={`${panel} p-5`}>

            <div className="flex items-center justify-between">
              <p className="text-sm text-zinc-400">
                {label}
              </p>

              <Icon size={18} className="text-indigo-400" />
            </div>

            <p className="mt-3 text-3xl font-semibold">
              {value ?? "—"}
            </p>

          </div>
        ))}

      </div>}

      {statsQuery.isError && (
        <div className="rounded-lg border border-red-500/30 p-4 text-sm text-red-400">
          Unable to load library statistics.
        </div>
      )}

      <details open={!isReviewQueue} className={`${panel} px-4 py-2 open:space-y-4 open:py-4`}>
        <summary className="text-sm text-zinc-300">Filters · {clipsQuery.data?.total ?? "…"} {isReviewQueue ? "groups" : "clips"} · {formatStatus(sortBy)}</summary>

        <div className="flex flex-wrap items-center gap-3">

          <div className="relative min-w-48 flex-1">

            <Search
              size={16}
              className="absolute left-3 top-3 text-zinc-400"
            />

            <input
              value={search}
              maxLength={200}
              aria-label="Search clips"
              placeholder="Search clips..."
              className={`${control} w-full pl-9`}
              onChange={(event) => {
                setSearch(event.target.value);
                setPage(1);
              }}
            />

          </div>

          <select
            value={reviewStatus}
            aria-label="Review status"
            hidden={isReviewQueue}
            className={`${control} disabled:opacity-60`}
            onChange={(event) => {
              setReviewStatus(event.target.value);
              setPage(1);
            }}
          >
            <option value="">All review statuses</option>
            <option value="pending_review">Pending review</option>
            <option value="approved">Approved</option>
            <option value="rejected">Rejected</option>
            <option value="not_ready">Not ready</option>
          </select>

          <select
            value={qualityStatus}
            aria-label="Quality status"
            className={control}
            onChange={(event) => {
              setQualityStatus(event.target.value);
              setPage(1);
            }}
          >
            <option value="">All quality statuses</option>
            <option value="passed">Passed</option>
            <option value="passed_with_warnings">
              Passed with warnings
            </option>
            <option value="failed">Failed</option>
          </select>

          <select
            value={sortBy}
            aria-label="Sort clips"
            className={control}
            onChange={(event) => {
              setSortBy(event.target.value);
              setPage(1);
            }}
          >
            <option value="newest">Newest first</option>
            <option value="oldest">Oldest first</option>
            <option value="highest_score">Highest score</option>
            <option value="lowest_score">Lowest score</option>
            <option value="longest">Longest duration</option>
            <option value="shortest">Shortest duration</option>
          </select>

          <button
            type="button"
            onClick={clearFilters}
            className="px-2 text-sm text-zinc-400 hover:text-white"
          >
            Clear
          </button>

        </div>

      </details>

      {clipsQuery.isPending ? (

        <div className={`${panel} p-12 text-center text-zinc-400`}>
          {isReviewQueue ? "Loading review queue…" : "Loading clip library…"}
        </div>

      ) : clipsQuery.isError ? (

        <div className={`${panel} space-y-3 p-12 text-center`}>

          <p className="text-red-400">
            Unable to load clips.
          </p>

          <p className="text-sm text-zinc-400">
            {clipsQuery.error.message}
          </p>

          <button
            type="button"
            onClick={refresh}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm"
          >
            Try again
          </button>

        </div>

      ) : missingFocus ? (
        <section role="alert" className={panel + " space-y-3 p-6 text-sm"}>
          <h2 className="text-lg font-semibold">This clip is no longer in the review queue</h2>
          <p className="text-zinc-400">It may already have a decision or belong to a different profile.</p>
          <div className="flex flex-wrap gap-4 text-indigo-300">
            <Link href={`/clips?clip=${encodeURIComponent(focus!)}`}>Inspect this clip</Link>
            <button onClick={clearFilters}>Show pending clips</button>
          </div>
        </section>
      ) : clips.length === 0 ? (

        <div className={`${panel} space-y-3 p-12 text-center`}>

          <Film
            size={32}
            className="mx-auto text-zinc-600"
          />

          <h3 className="font-medium">
            {isReviewQueue
              ? "No matching clips awaiting review"
              : "No clips found"}
          </h3>

          <p className="text-sm text-zinc-400">
            {isReviewQueue
              ? "Your review queue is clear, or no clips match your current filters."
              : "Generate new clips or adjust your filters."}
          </p>

          <button
            type="button"
            onClick={clearFilters}
            className="text-sm text-indigo-400"
          >
            Clear filters
          </button>

        </div>

      ) : isReviewQueue ? (
        <div className="review-stage grid min-w-0 gap-5 lg:grid-cols-[minmax(240px,0.85fr)_minmax(300px,1fr)] 2xl:grid-cols-[minmax(280px,1fr)_minmax(320px,1fr)_240px]">
          <section className="min-w-0 lg:sticky lg:top-20 lg:self-start">
            <div className="review-player flex min-h-52 items-center justify-center overflow-hidden rounded-2xl border border-white/10 bg-black">
              {current.preview_url ? <video id={"player-"+current.clip_id} key={current.clip_id} src={getPreviewUrl(current)} poster={posterUrl(current)} controls playsInline preload="metadata"
                onError={() => setFailedPreview(current.clip_id)} onCanPlay={() => setFailedPreview(undefined)}
                aria-label={current.title} className="max-h-[clamp(13rem,calc(100dvh_-_24rem),48dvh)] w-full object-contain sm:max-h-[clamp(13rem,calc(100dvh_-_27rem),62dvh)]"/> : <p>Preview unavailable</p>}
            </div>
            <p className="mt-2 text-sm text-zinc-400">{formatDuration(current.duration_seconds)} · Group {(page-1)*pageSize+clips.indexOf(current)+1} of {clipsQuery.data?.total}</p>
          </section>
          <section key={current.clip_id} className="min-w-0 space-y-4">
            <div className="flex flex-wrap gap-2"><StatusBadge status={current.quality_status}/><StatusBadge status={current.review_status}/></div>
            <h2 className="text-xl font-semibold">{current.title}</h2>
            <ReviewContext key={current.clip_id} clip={current} choose={setFocus}/>
            {current.preview_url && failedPreview !== current.clip_id ? <ClipReviewPanel clip={current} navigate={clips.length > 1 || totalPages > 1 ? navigateClip : undefined} onUpdated={updated => {
              if (updated.review_status !== "pending_review") {
                if (clips.length === 1 && page > 1) setPage(page - 1);
                const next = clips[(clips.indexOf(current) + 1) % clips.length];
                setFocus(next?.clip_id === current.clip_id ? undefined : next?.clip_id);
              }
            }}/> : <p role="alert" className="text-sm text-amber-300">Preview unavailable. Check the render before making a decision.</p>}
            {[
              ["Quality report", <ClipQualityDetails key="quality" clipId={current.clip_id}/>],
              ["Title and description", <ClipMetadataEditor key={current.clip_id+":"+ current.title} clip={current} onUpdated={refresh}/>],
              ["Scoring evidence", <ClipScoringPanel key="score" clipId={current.clip_id}/>],
              ["Export and delivery", <ClipDeliveryPanel key="delivery" clip={current}/>],
            ].map(([name, content]) => <details key={String(name)} className={panel + " p-4 text-sm"}>
              <summary className="font-medium text-zinc-300">{name}</summary><div className="mt-3">{content}</div>
            </details>)}
            <Link className="text-sm text-indigo-300" href="/clips">Open clip library →</Link>
          </section>
          <section className="min-w-0 lg:col-span-2 2xl:col-span-1">
            <h2 className="mb-3 font-semibold">In this queue · {clipsQuery.data?.total} groups</h2>
            <div className="grid gap-2 sm:grid-cols-2 2xl:grid-cols-1">
              {clips.map((clip,i) => <button key={clip.clip_id} aria-pressed={clip === current}
                className="flex items-center gap-3 rounded-xl border border-white/10 p-3 text-left text-sm text-zinc-300 hover:bg-white/5 aria-pressed:border-indigo-400/60 aria-pressed:bg-indigo-400/10"
                onClick={() => setFocus(clip.clip_id)}>
                <span className="text-xs text-indigo-300">{(page-1)*pageSize+i+1}</span>
                <span className="min-w-0"><span className="line-clamp-2">{clip.title}</span>
                  {!!clip.copies?.length && <span className="text-xs text-amber-300">{clip.copies.length+1} copies</span>}</span>
              </button>)}
            </div>
          </section>
        </div>
      ) : (
        <div className="grid gap-5 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">

          {clips.map((clip) => (
            <ClipCard
              key={clip.clip_id}
              clip={clip}
              onPreview={() => setInspect(clip.clip_id)}
            />
          ))}

        </div>

      )}

      {totalPages > 1 && (
        <div className="flex items-center justify-between">

          <p className="text-sm text-zinc-400">
            Page {page} of {totalPages}
          </p>

          <div className="flex gap-2">

            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage(page - 1)}
              className={`${control} disabled:opacity-30`}
              aria-label="Previous page"
            >
              <ChevronLeft size={18} />
            </button>

            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage(page + 1)}
              className={`${control} disabled:opacity-30`}
              aria-label="Next page"
            >
              <ChevronRight size={18} />
            </button>

          </div>
        </div>
      )}

      {inspect && detail.isPending && <p role="status">Opening clip…</p>}
      {inspect && detail.isError && <p role="alert">Clip unavailable in this profile.</p>}
      {previewClip && (
        <ClipPreview
          key={previewClip.clip_id}
          clip={previewClip}
          choose={setInspect}
          onClose={() => {
            window.history.replaceState(null, "", "/clips");
            setInspect(undefined);
          }}
          onUpdated={() => { void detail.refetch(); refresh(); }}
        />
      )}

    </div>
  );
}
