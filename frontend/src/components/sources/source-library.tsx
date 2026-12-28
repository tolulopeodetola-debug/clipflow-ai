"use client";

import { ImportSources } from "./import-sources";
import { Registry, Similarity } from "./registry";
import { Observations } from "./observations";
import { RightsEditor } from "./rights";
import { useState } from "react";

import {
  Video,

  Search,
  Sparkles,
  Play,
  RefreshCw,
} from "lucide-react";

import {
  useVideos, useOperations,
  useJobs,
} from "@/hooks/use-dashboard";

import {
  VideoUpload,
} from "./video-upload";

import {
  ProcessDialog,
} from "./process-dialog";

import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";

import {
  formatBytes,
  formatStatus,
} from "@/utils/format";

import { api } from "@/lib/api";

import type {
  SourceVideo,
} from "@/types/api";

export function SourceLibrary() {
  const videos = useVideos();
  const ops = useOperations();
  const jobs = useJobs();

  const [search, setSearch] = useState("");

  const [selected, setSelected] =
    useState<SourceVideo | null>(null);

  const [preview, setPreview] =
    useState<SourceVideo | null>(null);

  const filtered = (videos.data?.videos ?? [])
    .filter((video) =>
      video.original_filename
        .toLowerCase()
        .includes(search.toLowerCase())
    );

  const activeVideos = new Set(
    (jobs.data?.jobs ?? [])
      .filter(
        (job) =>
          job.status === "queued" ||
          job.status === "running"
      )
      .map((job) => job.video_id)
  );

  return (
    <div className="space-y-7">

      <div>
        <h1 className="text-3xl font-bold">
          Sources
        </h1>

        <p className="mt-2 text-sm text-zinc-400">
          Import and manage your source content.
        </p>
      </div>

      <div className="grid gap-5 xl:grid-cols-2">

        <VideoUpload />

        <ImportSources />

      </div>

      <section id="permissions" className="scroll-mt-24 rounded-xl border border-zinc-800 bg-zinc-900">

        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-zinc-800 p-5">

          <div>
            <h2 className="text-lg font-semibold">
              Source library
            </h2>

            <p className="mt-1 text-xs text-zinc-500">
              {videos.data?.count ?? 0} source videos · {ops.data?.permissions_to_verify ?? "…"} need permission evidence
            </p>
          </div>

          <div className="flex items-center gap-2">

            <div className="flex items-center gap-2 rounded-lg border border-zinc-700 bg-zinc-950 px-3">
              <Search className="h-4 w-4 text-zinc-500" />

              <input
                aria-label="Search source videos"
                value={search}
                onChange={(event) =>
                  setSearch(event.target.value)
                }
                placeholder="Search videos..."
                className="w-36 bg-transparent py-2 text-sm outline-none"
              />
            </div>

            <button
              type="button"
              aria-label="Refresh sources"
              onClick={() => {
                void videos.refetch();
                void jobs.refetch();
              }}
              className="rounded-lg border border-zinc-700 p-2.5"
            >
              <RefreshCw className="h-4 w-4" />
            </button>

          </div>
        </div>

        {videos.isPending && (
          <p className="p-6 text-sm text-zinc-400">
            Loading source videos...
          </p>
        )}

        {videos.isError && (
          <p className="p-6 text-sm text-red-400">
            {videos.error.message}
          </p>
        )}

        {jobs.isError && (
          <p className="p-4 text-sm text-amber-400">
            Processing status is temporarily unavailable.
          </p>
        )}

        {!videos.isPending &&
          !videos.isError &&
          filtered.length === 0 && (
            <p className="p-8 text-center text-sm text-zinc-500">
              No matching source videos.
            </p>
          )}

        <div className="divide-y divide-zinc-800">

          {filtered.map((video) => {
            const active = activeVideos.has(video.video_id);

            return (
              <div
                key={video.video_id} id={`rights-${video.video_id}`} style={{scrollMarginTop: 92}}
                className="flex flex-wrap items-center gap-4 p-5"
              >

                <div className="rounded-lg bg-indigo-500/10 p-4">
                  <Video className="h-6 w-6 text-indigo-400" />
                </div>

                <div className="min-w-[180px] flex-1">

                  <p className="break-all text-sm font-medium">
                    {video.original_filename}
                  </p>

                  <p className="mt-2 text-xs text-zinc-500">
                    {formatBytes(video.file_size_bytes)}
                    {" · "}
                    {active
                      ? "Processing"
                      : formatStatus(video.status)}
                  </p>

                </div>

                <button
                  type="button"
                  onClick={() => setPreview(video)}
                  className="flex items-center gap-2 rounded-lg border border-zinc-700 px-3 py-2 text-sm hover:bg-zinc-800"
                >
                  <Play className="h-4 w-4" />
                  Preview
                </button>

                <button
                  type="button"
                  disabled={
                    active ||
                    jobs.isPending ||
                    jobs.isError
                  }
                  onClick={() => setSelected(video)}
                  className="flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium hover:bg-indigo-500 disabled:opacity-40"
                >
                  <Sparkles className="h-4 w-4" />

                  {active
                    ? "Processing"
                    : "Process video"}
                </button>
                <Similarity id={video.video_id} />
                <Observations id={video.video_id} />
                <RightsEditor id={video.video_id} legacy={ops.data?.permission_gap_ids?.includes(video.video_id)} />

              </div>
            );
          })}

        </div>

      </section>

      <details className="space-y-4 text-sm"><summary>Source registry and retrieval history</summary><Registry /></details>

      {selected && (
        <ProcessDialog
          video={selected}
          onClose={() => setSelected(null)}
        />
      )}

      {preview && (
        <Dialog
          open
          onOpenChange={(open) => {
            if (!open) setPreview(null);
          }}
        >
          <DialogContent className="border-zinc-800 bg-zinc-950 text-white sm:max-w-3xl">

            <DialogTitle className="break-all pr-6">
              {preview.original_filename}
            </DialogTitle>

            <DialogDescription>
              Original source video
            </DialogDescription>

            <video
              controls
              playsInline
              preload="metadata"
              src={api.videos.previewUrl(preview.video_id)}
              className="max-h-[70vh] w-full rounded-lg bg-black"
            />

          </DialogContent>
        </Dialog>
      )}

    </div>
  );
}
