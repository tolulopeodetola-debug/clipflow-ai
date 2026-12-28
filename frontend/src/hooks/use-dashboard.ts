"use client";

import { useQuery } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api/client";
import { api } from "@/lib/api";

export function useBackendHealth() {
  return useQuery({
    queryKey: ["backend", "health"],
    queryFn: ({ signal }) => api.health(signal),
    refetchInterval: 15000,
  });
}

export function useClipStats() {
  return useQuery({
    queryKey: ["clips", "stats"],
    queryFn: ({ signal }) => api.clips.stats(signal),
    refetchInterval: 10000,
  });
}

export function useVideos() {
  return useQuery({
    queryKey: ["videos"],
    queryFn: ({ signal }) => api.videos.list(signal),
    refetchInterval: 15000,
  });
}

export function useJobs() {
  return useQuery({
    queryKey: ["jobs"],
    queryFn: ({ signal }) => api.jobs.list(signal),
    refetchInterval: 5000,
  });
}

export function useRecentClips() {
  return useQuery({
    queryKey: ["clips", "recent"],
    queryFn: ({ signal }) =>
      api.clips.list(
        {
          sort_by: "newest",
          page_size: "5",
        },
        signal
      ),
    refetchInterval: 15000,
  });
}

type Operations = {
  status: string;
  autopilot_enabled: boolean;
  pending_reviews: number;
  review_groups: number;
  unique_media: number;
  duplicate_records: number;
  unverified_media: number;
  planned_exports: number;
  overdue_exports: number;
  permissions_to_verify: number;
  legacy_permission_video_ids: string[];
  permission_gap_ids: string[];
  worker_issues: string[];
  workers: {mode?: string; worker_name: string; status: string; last_seen_at: string | null; last_error: string | null}[];
  active_alerts: {id: string; severity: string; category: string; message: string}[];
};

export function useOperations() {
  return useQuery({
    queryKey: ["ops-health"],
    queryFn: ({ signal }) => apiRequest<Operations>("/operations/health", { signal }),
    refetchInterval: 15000,
    retry: false,
  });
}
