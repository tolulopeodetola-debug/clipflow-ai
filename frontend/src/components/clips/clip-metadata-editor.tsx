"use client";

import { useState } from "react";

import {
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";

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

    </section>
  );
}
