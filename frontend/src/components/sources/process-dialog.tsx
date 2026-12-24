"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

import {
  Sparkles,
  Loader2,
  AlertCircle,
  CheckCircle2,
} from "lucide-react";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";

import {
  useProcessVideo,
} from "@/hooks/use-production";

import type {
  SourceVideo,
} from "@/types/api";

const stages = [
  "Audio extraction",
  "AI transcription",
  "Engaging moment detection",
  "Vertical clip rendering",
  "Automatic captions",
  "Quality control",
];

export function ProcessDialog({
  video,
  onClose,
}: {
  video: SourceVideo;
  onClose: () => void;
}) {
  const router = useRouter();

  const [maxClips, setMaxClips] = useState(5);
  const [language, setLanguage] = useState("auto");

  const process = useProcessVideo();

  async function submit() {
    try {
      await process.mutateAsync({
        videoId: video.video_id,
        request: {
          max_clips: maxClips,
          language:
            language === "auto"
              ? null
              : language,
        },
      });

      onClose();

      router.push("/processing");
    } catch {
      // Mutation state displays the backend error.
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !process.isPending) {
          onClose();
        }
      }}
    >
      <DialogContent className="max-h-[90vh] overflow-y-auto border-zinc-800 bg-zinc-950 text-zinc-100 sm:max-w-lg">

        <DialogHeader>
          <DialogTitle>
            Configure AI processing
          </DialogTitle>

          <DialogDescription className="break-all text-zinc-400">
            {video.original_filename}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-5 py-3">

          <div>
            <label
              htmlFor="max-clips"
              className="flex justify-between text-sm font-medium"
            >
              Maximum clips
              <span className="text-indigo-400">
                {maxClips}
              </span>
            </label>

            <input
              id="max-clips"
              type="range"
              min={1}
              max={10}
              step={1}
              value={maxClips}
              disabled={process.isPending}
              onChange={(event) =>
                setMaxClips(Number(event.target.value))
              }
              className="mt-4 w-full accent-indigo-500"
            />

            <div className="mt-1 flex justify-between text-xs text-zinc-500">
              <span>1 clip</span>
              <span>10 clips</span>
            </div>
          </div>

          <div>
            <label
              htmlFor="language"
              className="text-sm font-medium"
            >
              Transcription language
            </label>

            <select
              id="language"
              value={language}
              disabled={process.isPending}
              onChange={(event) =>
                setLanguage(event.target.value)
              }
              className="mt-2 w-full rounded-lg border border-zinc-700 bg-zinc-900 p-3 text-sm"
            >
              <option value="auto">Auto-detect</option>
              <option value="en">English</option>
              <option value="fr">French</option>
              <option value="es">Spanish</option>
              <option value="pt">Portuguese</option>
              <option value="ja">Japanese</option>
            </select>
          </div>

          <div className="rounded-lg border border-zinc-800 bg-zinc-900 p-4">

            <p className="mb-3 text-sm font-medium">
              Automatic processing stages
            </p>

            <div className="space-y-2">
              {stages.map((stage) => (
                <div
                  key={stage}
                  className="flex items-center gap-2 text-sm text-zinc-400"
                >
                  <CheckCircle2 className="h-4 w-4 text-emerald-400" />
                  {stage}
                </div>
              ))}
            </div>
          </div>

          <p className="text-xs text-zinc-500">
            Processing runs in the background.
            Generated clips will require review before publishing.
            AI processing may incur API usage costs.
          </p>

          {process.isError && (
            <div role="alert" className="flex gap-2 text-sm text-red-400">
              <AlertCircle className="h-5 w-5 shrink-0" />
              {process.error.message}
            </div>
          )}

          <button
            type="button"
            disabled={process.isPending}
            onClick={submit}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 p-3 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50"
          >
            {process.isPending ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Submitting job...
              </>
            ) : (
              <>
                <Sparkles className="h-4 w-4" />
                Start AI processing
              </>
            )}
          </button>

        </div>
      </DialogContent>
    </Dialog>
  );
}
