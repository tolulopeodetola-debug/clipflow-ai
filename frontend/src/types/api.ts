export type ReviewStatus =
  | "not_ready"
  | "pending_review"
  | "approved"
  | "rejected";

export type QualityStatus =
  | "passed"
  | "passed_with_warnings"
  | "failed";

export type JobStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "interrupted";

export interface ClipStats {
  total_candidates: number;
  total_clips: number;
  rendered_candidates: number;
  unrendered_candidates: number;
  review_status: Record<ReviewStatus, number>;
  quality_status: Record<QualityStatus, number>;
  total_duration_seconds: number;
  total_file_size_bytes: number;
}

export interface SourceVideo {
  video_id: string;
  original_filename: string;
  stored_filename: string;
  file_size_bytes: number;
  status: string;
  created_at: string;
}

export interface VideoList {
  count: number;
  videos: SourceVideo[];
}

export interface ProcessingJob {
  job_id: string;
  video_id: string;
  status: JobStatus;
  current_stage: string;
  progress: number;
  max_clips: number;
  language: string | null;
  attempt_count: number;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface JobList {
  count: number;
  jobs: ProcessingJob[];
}

export interface Clip {
  clip_id: string;
  candidate_id: string;
  video_id: string;
  job_id: string;
  workspace_id: string;
  source_filename: string;
  version: number;
  title: string;
  description: string | null;
  hashtags: string[];
  hook: string | null;
  engagement_score: number;
  start_seconds: number;
  end_seconds: number;
  duration_seconds: number;
  file_size_bytes: number;
  width: number;
  height: number;
  video_codec: string;
  audio_codec: string;
  quality_status: QualityStatus;
  review_status: ReviewStatus;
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

export interface HealthResponse {
  status: string;
}

export interface ProcessingRequest {
  max_clips: number;
  language: string | null;
}
