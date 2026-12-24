"use client";

import {
  useRef,
  useState,
} from "react";

import {
  UploadCloud,
  Loader2,
  CheckCircle2,
  AlertCircle,
  FileVideo,
  X,
} from "lucide-react";

import {
  useUploadVideo,
} from "@/hooks/use-production";

import {
  formatBytes,
} from "@/utils/format";

const MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024;

const ALLOWED_EXTENSIONS = [
  "mp4",
  "mov",
  "m4v",
  "webm",
];

export function VideoUpload() {
  const inputRef = useRef<HTMLInputElement>(null);

  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [dragging, setDragging] = useState(false);
  const [success, setSuccess] = useState("");

  const upload = useUploadVideo();

  function selectFile(selected?: File) {
    if (!selected || upload.isPending) return;

    setError("");
    setSuccess("");
    setFile(null);
    upload.reset();

    const extension = selected.name
      .split(".")
      .pop()
      ?.toLowerCase();

    if (
      !extension ||
      !ALLOWED_EXTENSIONS.includes(extension)
    ) {
      setError("Unsupported video format.");
      return;
    }

    if (selected.size === 0) {
      setError("The selected file is empty.");
      return;
    }

    if (selected.size > MAX_FILE_SIZE) {
      setError("The video exceeds the 2 GB limit.");
      return;
    }

    setFile(selected);
  }

  async function submit() {
    if (!file || upload.isPending) return;

    setError("");
    setSuccess("");

    try {
      const result = await upload.mutateAsync(file);

      setSuccess(result.duplicate ? "Duplicate file recorded. Check the registry before processing." : `${file.name} uploaded successfully.`);

      setFile(null);

      if (inputRef.current) {
        inputRef.current.value = "";
      }
    } catch (error) {
      setError(
        error instanceof Error
          ? error.message
          : "Video upload failed."
      );
    }
  }

  return (
    <section className="rounded-xl border border-zinc-800 bg-zinc-900 p-6">

      <h2 className="text-lg font-semibold">
        Upload source video
      </h2>

      <p className="mt-1 text-sm text-zinc-400">
        Add content to your production workspace.
      </p>

      <input
        ref={inputRef}
        type="file"
        accept=".mp4,.mov,.m4v,.webm"
        className="hidden"
        disabled={upload.isPending}
        onChange={(event) => {
          selectFile(event.target.files?.[0]);
          event.target.value = "";
        }}
      />

      <button
        type="button"
        disabled={upload.isPending}
        onClick={() => inputRef.current?.click()}
        onDragOver={(event) => {
          event.preventDefault();
          if (!upload.isPending) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          selectFile(event.dataTransfer.files[0]);
        }}
        className={`mt-5 flex w-full flex-col items-center rounded-xl border-2 border-dashed p-8 transition ${
          dragging
            ? "border-indigo-400 bg-indigo-500/10"
            : "border-zinc-700 bg-zinc-950 hover:border-indigo-500"
        }`}
      >
        <UploadCloud className="mb-4 h-10 w-10 text-indigo-400" />

        <span className="font-medium">
          Drop a video here or click to browse
        </span>

        <span className="mt-2 text-xs text-zinc-500">
          MP4, MOV, M4V, WEBM · Up to 2 GB
        </span>
      </button>

      {file && (
        <div className="mt-4 flex items-center gap-3 rounded-lg border border-zinc-800 bg-zinc-950 p-4">

          <FileVideo className="h-6 w-6 shrink-0 text-indigo-400" />

          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium">
              {file.name}
            </p>

            <p className="text-xs text-zinc-500">
              {formatBytes(file.size)}
            </p>
          </div>

          <button
            type="button"
            aria-label="Remove selected file"
            disabled={upload.isPending}
            onClick={() => setFile(null)}
            className="text-zinc-400 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {error && (
        <div role="alert" className="mt-4 flex gap-2 text-sm text-red-400">
          <AlertCircle className="h-5 w-5 shrink-0" />
          {error}
        </div>
      )}

      {success && (
        <div role="status" className="mt-4 flex gap-2 text-sm text-emerald-400">
          <CheckCircle2 className="h-5 w-5 shrink-0" />
          {success}
        </div>
      )}

      <button
        type="button"
        disabled={!file || upload.isPending}
        onClick={submit}
        className="mt-5 flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-3 text-sm font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-40"
      >
        {upload.isPending ? (
          <>
            <Loader2 className="h-4 w-4 animate-spin" />
            Uploading video...
          </>
        ) : (
          <>
            <UploadCloud className="h-4 w-4" />
            Upload video
          </>
        )}
      </button>

    </section>
  );
}
