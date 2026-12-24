"use client";

import { useQuery } from "@tanstack/react-query";

import { getClipScoring } from "./clip-api";

export function clipScoringQueryKey(
  clipId: string | null,
) {
  return ["clips", "scoring", clipId] as const;
}

export function useClipScoring(
  clipId: string | null,
) {
  return useQuery({
    queryKey: clipScoringQueryKey(clipId),

    queryFn: ({ signal }) => {
      if (!clipId) {
        throw new Error(
          "A clip identifier is required.",
        );
      }

      return getClipScoring(
        clipId,
        signal,
      );
    },

    enabled: Boolean(clipId),

    staleTime: 0,

    gcTime: 5 * 60 * 1000,

    retry: false,

    refetchOnMount: true,

    refetchOnWindowFocus: true,

    refetchOnReconnect: true,
  });
}
