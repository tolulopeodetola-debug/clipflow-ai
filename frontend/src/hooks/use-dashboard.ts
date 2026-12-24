"use client";

import { useQuery } from "@tanstack/react-query";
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
