import { profileUrl } from "@/lib/profile-store";
import {
  apiRequest,
  backendUrl,
  ApiError,
} from "./client";

import type {
  ClipStats,
  VideoList,
  JobList,
  ClipList,
  HealthResponse,
  ProcessingRequest,
  ProcessingJob,
} from "@/types/api";

export const api = {
  health: async (
    signal?: AbortSignal
  ): Promise<HealthResponse> => {
    const response = await fetch(
      backendUrl("/health"),
      {
        cache: "no-store",
        signal,
      }
    );

    if (!response.ok) {
      throw new ApiError(
        response.status,
        "Backend health check failed."
      );
    }

    return response.json();
  },

  clips: {
    stats: (signal?: AbortSignal) =>
      apiRequest<ClipStats>(
        "/clips/stats",
        { signal }
      ),

    list: (
      params: Record<string, string> = {},
      signal?: AbortSignal
    ) => {
      const query = new URLSearchParams(params);

      return apiRequest<ClipList>(
        `/clips?${query.toString()}`,
        { signal }
      );
    },
  },

  videos: {
    list: (signal?: AbortSignal) =>
      apiRequest<VideoList>(
        "/videos",
        { signal }
      ),

    upload: (file: File) => {
      const formData = new FormData();

      formData.append("file", file);

      return apiRequest<{duplicate: boolean}>(
        "/videos/upload",
        {
          method: "POST",
          body: formData,
        }
      );
    },

    process: (
      videoId: string,
      request: ProcessingRequest
    ) =>
      apiRequest<ProcessingJob>(
        `/videos/${encodeURIComponent(videoId)}/process`,
        {
          method: "POST",
          body: JSON.stringify(request),
        }
      ),

    previewUrl: (videoId: string) =>
      profileUrl(backendUrl(
        `/api/v1/videos/${encodeURIComponent(videoId)}/file`
      )),
  },

  jobs: {
    list: (signal?: AbortSignal) =>
      apiRequest<JobList>(
        "/jobs",
        { signal }
      ),

    get: (
      jobId: string,
      signal?: AbortSignal
    ) =>
      apiRequest<ProcessingJob>(
        `/jobs/${encodeURIComponent(jobId)}`,
        { signal }
      ),

    retry: (jobId: string) =>
      apiRequest<ProcessingJob>(
        `/jobs/${encodeURIComponent(jobId)}/retry`,
        {
          method: "POST",
        }
      ),
  },
};
