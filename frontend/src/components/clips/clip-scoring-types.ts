export const SCORING_DIMENSIONS = [
  "engagement",
  "virality",
  "trending",
  "views",
  "retention",
  "hook",
  "audience_relevance",
  "uniqueness",
] as const;

export type ScoringDimension =
  (typeof SCORING_DIMENSIONS)[number];

export type ScoringStage =
  | "preliminary"
  | "final";

export type ScoringStatus =
  | "not_scored"
  | "preliminary_only"
  | "final_available";

export type ScoringEligibilityStatus =
  | "pending"
  | "eligible"
  | "blocked"
  | "insufficient_evidence";

export type ScoringDimensionStatus =
  | "missing_evidence"
  | "below_threshold"
  | "meets_threshold";

export interface ScoringDimensionResult {
  score: number | null;
  weight: number;
  threshold: number;
  status: ScoringDimensionStatus;
}

export interface ScoringPolicySummary {
  policy_id: string;
  version: number;
  name: string;
  minimum_overall_score: number;
  minimum_confidence: number;
}

export interface ClipScoringAssessment {
  score_id: string;
  candidate_id: string;
  clip_asset_id: string | null;

  scoring_stage: ScoringStage;

  overall_score: number | null;
  confidence_score: number | null;

  eligibility_status: ScoringEligibilityStatus;

  blockers: string[];

  evidence_coverage: number;

  available_dimensions: ScoringDimension[];
  missing_dimensions: ScoringDimension[];

  dimensions: Record<
    ScoringDimension,
    ScoringDimensionResult
  >;

  policy: ScoringPolicySummary;

  model_name: string | null;
  scoring_engine_version: string;
  created_at: string;
}

export interface ClipScoringResponse {
  schema_version: "1.0";

  clip_asset_id: string;
  candidate_id: string;

  scoring_status: ScoringStatus;

  quality_status:
    | "passed"
    | "passed_with_warnings"
    | "failed";

  review_status:
    | "not_ready"
    | "pending_review"
    | "approved"
    | "rejected";

  preliminary: ClipScoringAssessment | null;
  final: ClipScoringAssessment | null;
}

export const SCORING_DIMENSION_LABELS: Record<
  ScoringDimension,
  string
> = {
  engagement: "Engagement",
  virality: "Virality",
  trending: "Trending potential",
  views: "Views potential",
  retention: "Retention",
  hook: "Hook strength",
  audience_relevance: "Audience relevance",
  uniqueness: "Uniqueness",
};

export const SCORING_ELIGIBILITY_LABELS: Record<
  ScoringEligibilityStatus,
  string
> = {
  pending: "Pending assessment",
  eligible: "Eligible",
  blocked: "Blocked",
  insufficient_evidence: "Insufficient evidence",
};
