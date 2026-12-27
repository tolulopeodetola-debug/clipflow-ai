import { getActiveProfileSlug, profileUrl } from "@/lib/profile-store";
import type {
  ClipScoringResponse,
} from "./clip-scoring-types";

const configuredBase =
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://127.0.0.1:8000";

const API_ROOT = configuredBase
  .replace(/\/+$/, "")
  .replace(/\/api\/v1$/, "");

export const CLIP_API = `${API_ROOT}/api/v1`;

export interface Clip {
  clip_id: string;
  candidate_id: string;
  video_id: string;
  job_id: string;
  source_filename: string;
  title: string;
  description: string | null;
  hashtags: string[];
  hook: string | null;
  engagement_score: number;
  duration_seconds: number;
  file_size_bytes: number;
  width: number;
  height: number;
  version: number;
  quality_status: string;
  review_status: string;
  preview_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface ClipList {
  total: number;
  count: number;
  page: number;
  page_size: number;
  total_pages: number;
  clips: Clip[];
}

export interface ClipStats {
  total_candidates: number;
  total_clips: number;
  rendered_candidates: number;
  unrendered_candidates: number;

  review_status: {
    not_ready: number;
    pending_review: number;
    approved: number;
    rejected: number;
  };

  quality_status: {
    passed: number;
    passed_with_warnings: number;
    failed: number;
  };

  total_duration_seconds: number;
  total_file_size_bytes: number;
}

async function request<T>(
  path: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(
    `${CLIP_API}${path}`,
    {
      headers: { "X-ClipFlow-Profile": getActiveProfileSlug() },
      cache: "no-store",
      signal,
    },
  );

  if (!response.ok) {
    throw new Error(
      `Request failed: HTTP ${response.status}`,
    );
  }

  return response.json() as Promise<T>;
}

export function getClips(
  params: URLSearchParams,
  signal?: AbortSignal,
) {
  return request<ClipList>(
    `/clips?${params.toString()}`,
    signal,
  );
}

export function getClipStats(
  signal?: AbortSignal,
) {
  return request<ClipStats>(
    "/clips/stats",
    signal,
  );
}

export function getPreviewUrl(
  clip: Clip,
): string | undefined {
  if (!clip.preview_url) {
    return undefined;
  }

  return profileUrl(new URL(
    clip.preview_url,
    `${API_ROOT}/`,
  ).toString());
}

export function getClipScoring(
  clipId: string,
  signal?: AbortSignal,
): Promise<ClipScoringResponse> {
  return request<ClipScoringResponse>(
    `/clips/${encodeURIComponent(clipId)}/scoring`,
    signal,
  );
}
