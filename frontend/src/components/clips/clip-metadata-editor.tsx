"use client";

import { useState } from "react";

import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";

import {
  CheckCircle2,
  Pencil,
  Save,
  Loader2,
} from "lucide-react";

import type { Clip } from "./clip-api";

import {
  updateClipMetadata,
} from "./clip-management-api";

const fieldClass =
  "w-full rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2.5 text-sm text-zinc-200 outline-none focus:border-indigo-500 disabled:opacity-50";

interface Props {
  clip: Clip;
  onUpdated: (clip: Clip) => void;
}

export function ClipMetadataEditor({
  clip,
  onUpdated,
}: Props) {
  const queryClient = useQueryClient();

  const [editing, setEditing] = useState(false);

  const [title, setTitle] = useState(clip.title);

  const [description, setDescription] = useState(
    clip.description ?? "",
  );

  const [hashtags, setHashtags] = useState(
    clip.hashtags.join(", "),
  );

  const [message, setMessage] = useState("");

  const [validationError, setValidationError] =
    useState("");

  const mutation = useMutation({
    mutationFn: updateMetadata,

    onSuccess: async (updatedClip) => {
      onUpdated(updatedClip);

      queryClient.setQueryData(
        ["clip-details", updatedClip.clip_id],
        updatedClip,
      );

      setEditing(false);

      setMessage("Metadata saved successfully.");

      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: ["clip-library"],
        }),

        queryClient.invalidateQueries({
          queryKey: ["clip-library-stats"],
        }),

        queryClient.invalidateQueries({
          queryKey: ["clips"],
        }),
      ]);
    },
  });

  function updateMetadata(data: {
    title: string;
    description: string;
    hashtags: string[];
  }) {
    return updateClipMetadata(
      clip.clip_id,
      data,
    );
  }

  function beginEditing() {
    setTitle(clip.title);
    setDescription(clip.description ?? "");
    setHashtags(clip.hashtags.join(", "));
    setMessage("");
    setValidationError("");
    mutation.reset();
    setEditing(true);
  }

  function cancelEditing() {
    setEditing(false);
    setValidationError("");
    mutation.reset();
  }

  function saveMetadata() {
    setValidationError("");
    setMessage("");

    const cleanTitle = title.trim();

    if (!cleanTitle) {
      setValidationError("A title is required.");
      return;
    }

    if (cleanTitle.length > 500) {
      setValidationError(
        "Title cannot exceed 500 characters.",
      );
      return;
    }

    if (description.length > 5000) {
      setValidationError(
        "Description cannot exceed 5000 characters.",
      );
      return;
    }

    const parsedTags = Array.from(
      new Set(
        hashtags
          .split(/[,\s]+/)
          .map((tag) => tag.trim())
          .filter(Boolean)
          .map((tag) => tag.replace(/^#+/, ""))
          .filter(Boolean)
          .map((tag) => `#${tag}`),
      ),
    );

    if (parsedTags.length > 30) {
      setValidationError(
        "A maximum of 30 hashtags is allowed.",
      );
      return;
    }

    mutation.mutate({
      title: cleanTitle,
      description: description.trim(),
      hashtags: parsedTags,
    });
  }

  return (
    <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">

      <div className="flex items-center justify-between gap-3">

        <h3 className="text-sm font-semibold">
          Clip metadata
        </h3>

        {!editing && clip.review_status !== "approved" && (
          <button
            type="button"
            onClick={beginEditing}
            className="flex items-center gap-2 rounded-lg border border-zinc-700 px-3 py-2 text-xs hover:bg-zinc-800"
          >
            <Pencil size={14} />
            Edit metadata
          </button>
        )}

      </div>

      {clip.review_status === "approved" && (
        <p className="rounded-lg bg-amber-500/10 p-3 text-xs text-amber-400">
          Reopen this approved clip before editing its metadata.
        </p>
      )}

      {editing && clip.review_status !== "approved" && (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            saveMetadata();
          }}
        >

          <div className="space-y-2">

            <label
              htmlFor="metadata-title"
              className="text-xs font-medium text-zinc-400"
            >
              Title
            </label>

            <input
              id="metadata-title"
              value={title}
              maxLength={500}
              disabled={mutation.isPending}
              onChange={(event) =>
                setTitle(event.target.value)
              }
              className={fieldClass}
              required
            />

            <p className="text-right text-xs text-zinc-500">
              {title.length}/500
            </p>

          </div>

          <div className="space-y-2">

            <label
              htmlFor="metadata-description"
              className="text-xs font-medium text-zinc-400"
            >
              Description
            </label>

            <textarea
              id="metadata-description"
              value={description}
              maxLength={5000}
              rows={5}
              disabled={mutation.isPending}
              onChange={(event) =>
                setDescription(event.target.value)
              }
              className={fieldClass}
            />

            <p className="text-right text-xs text-zinc-500">
              {description.length}/5000
            </p>

          </div>

          <div className="space-y-2">

            <label
              htmlFor="metadata-hashtags"
              className="text-xs font-medium text-zinc-400"
            >
              Hashtags
            </label>

            <textarea
              id="metadata-hashtags"
              value={hashtags}
              rows={3}
              disabled={mutation.isPending}
              placeholder="#Storytelling, #Shorts"
              onChange={(event) =>
                setHashtags(event.target.value)
              }
              className={fieldClass}
            />

            <p className="text-xs text-zinc-500">
              Separate hashtags with commas or spaces.
              Maximum 30 hashtags.
            </p>

          </div>

          {(validationError || mutation.isError) && (
            <p
              role="alert"
              className="rounded-lg bg-red-500/10 p-3 text-sm text-red-400"
            >
              {validationError ||
                mutation.error?.message}
            </p>
          )}

          <div className="flex gap-3">

            <button
              type="submit"
              disabled={mutation.isPending}
              className="flex flex-1 items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50"
            >
              {mutation.isPending ? (
                <Loader2
                  size={16}
                  className="animate-spin"
                />
              ) : (
                <Save size={16} />
              )}

              {mutation.isPending
                ? "Saving..."
                : "Save metadata"}
            </button>

            <button
              type="button"
              disabled={mutation.isPending}
              onClick={cancelEditing}
              className="rounded-lg border border-zinc-700 px-4 py-2.5 text-sm hover:bg-zinc-800 disabled:opacity-50"
            >
              Cancel
            </button>

          </div>

        </form>
      )}

      {message && (
        <div
          role="status"
          className="flex items-center gap-2 text-sm text-emerald-400"
        >
          <CheckCircle2 size={16} />
          {message}
        </div>
      )}

      {!editing && !message && (
        <p className="text-xs leading-relaxed text-zinc-500">
          Customize the title, description and hashtags
          before publishing this clip.
        </p>
      )}

      <CaptionQuickEditor clipId={clip.clip_id} />

    </section>
  );
}

type CaptionEventRow = {
  index: number;
  start: string;
  end: string;
  text: string;
};

function CaptionQuickEditor({ clipId }: { clipId: string }) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const [framing, setFraming] = useState<"pad" | "blur_fill" | "smart_crop">("blur_fill");
  const [loudnorm, setLoudnorm] = useState(true);

  const captions = useQuery({
    queryKey: ["clip-captions", clipId],
    queryFn: ({ signal }) =>
      apiRequest<{
        clip_id: string;
        version: number;
        editable: boolean;
        events: CaptionEventRow[];
      }>(`/clips/${clipId}/captions`, { signal }),
    enabled: open,
  });

  const rerender = useMutation({
    mutationFn: () => {
      const edits = Object.entries(drafts)
        .filter(([, value]) => value.trim().length > 0)
        .map(([idx, text]) => ({ index: Number(idx), text: text.trim() }));
      return apiRequest<{
        version: number;
        framing_mode: string;
        quality_status: string;
        passed_checks: number;
        total_checks: number;
      }>(`/clips/${clipId}/captions`, {
        method: "PUT",
        body: JSON.stringify({
          edits,
          framing_mode: framing,
          normalize_audio: loudnorm,
        }),
      });
    },
    onSuccess: async () => {
      setDrafts({});
      await Promise.all([
        client.invalidateQueries({ queryKey: ["clip-captions", clipId] }),
        client.invalidateQueries({ queryKey: ["clip-details", clipId] }),
        client.invalidateQueries({ queryKey: ["clip-library"] }),
      ]);
    },
  });

  return (
    <details
      className="mt-4 rounded-lg border border-zinc-800 bg-zinc-950 p-3 text-xs"
      onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}
    >
      <summary className="cursor-pointer font-medium text-indigo-300">
        Fix captions, framing & audio loudness
      </summary>
      {captions.isPending && <p className="mt-2 text-zinc-400">Loading subtitle events…</p>}
      {captions.isError && <p role="alert" className="mt-2 text-red-300">{captions.error.message}</p>}
      {captions.data && (
        <div className="mt-3 space-y-3">
          {!captions.data.editable && (
            <p className="text-amber-300">This clip already has a publishing handoff and cannot be re-rendered in place.</p>
          )}
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="text-zinc-300">
              Vertical framing mode
              <select
                value={framing}
                disabled={!captions.data.editable || rerender.isPending}
                onChange={(e) => setFraming(e.target.value as "pad" | "blur_fill" | "smart_crop")}
                className="mt-1 w-full rounded border border-zinc-700 bg-zinc-900 p-1.5 text-zinc-100"
              >
                <option value="blur_fill">Blurred 9:16 backdrop fill</option>
                <option value="smart_crop">Smart face-centered 9:16 crop</option>
                <option value="pad">Aspect-fit black letterbox pad</option>
              </select>
            </label>
            <label className="flex items-center gap-2 self-end pb-1.5 text-zinc-300">
              <input
                type="checkbox"
                checked={loudnorm}
                disabled={!captions.data.editable || rerender.isPending}
                onChange={(e) => setLoudnorm(e.target.checked)}
                className="h-4 w-4 accent-indigo-500"
              />
              <span>Normalize audio (-14 LUFS)</span>
            </label>
          </div>
          <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
            {captions.data.events.map((ev) => (
              <div key={ev.index} className="space-y-1">
                <span className="text-[10px] text-zinc-500">#{ev.index + 1} · {ev.start} → {ev.end}</span>
                <input
                  type="text"
                  disabled={!captions.data.editable || rerender.isPending}
                  value={drafts[ev.index] ?? ev.text}
                  onChange={(e) => setDrafts((prev) => ({ ...prev, [ev.index]: e.target.value }))}
                  className="w-full rounded border border-zinc-800 bg-zinc-900 px-2 py-1 text-zinc-100"
                />
              </div>
            ))}
          </div>
          <button
            type="button"
            disabled={!captions.data.editable || rerender.isPending}
            onClick={() => rerender.mutate()}
            className="rounded-lg bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-500 disabled:opacity-40"
          >
            {rerender.isPending ? "Re-rendering & running QC…" : "Save captions & re-render clip"}
          </button>
          {rerender.error && <p role="alert" className="text-red-300">{rerender.error.message}</p>}
          {rerender.data && (
            <p role="status" className="text-emerald-300">
              Re-rendered v{rerender.data.version} ({rerender.data.framing_mode}) · QC {rerender.data.quality_status} ({rerender.data.passed_checks}/{rerender.data.total_checks} checks).
            </p>
          )}
        </div>
      )}
    </details>
  );
}
