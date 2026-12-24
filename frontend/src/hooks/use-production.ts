"use client";

import {
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";

import { api } from "@/lib/api";

import type {
  ProcessingRequest,
} from "@/types/api";

export function useUploadVideo() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (file: File) =>
      api.videos.upload(file),

    onSuccess: async () => {
      await queryClient.invalidateQueries({queryKey:["registry"]});
      await queryClient.invalidateQueries({
        queryKey: ["videos"],
      });
    },
  });
}

export function useProcessVideo() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      videoId,
      request,
    }: {
      videoId: string;
      request: ProcessingRequest;
    }) =>
      api.videos.process(videoId, request),

    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: ["jobs"],
        }),
        queryClient.invalidateQueries({
          queryKey: ["videos"],
        }),
      ]);
    },
  });
}

export function useRetryJob() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (jobId: string) =>
      api.jobs.retry(jobId),

    onSuccess: async () => {
      await queryClient.invalidateQueries({
        queryKey: ["jobs"],
      });
    },
  });
}
