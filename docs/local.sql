CREATE INDEX ix_auto_sourcing_runs_triggered_at ON auto_sourcing_runs (triggered_at);
CREATE INDEX ix_auto_sourcing_runs_workspace_id ON auto_sourcing_runs (workspace_id);
CREATE INDEX ix_autopilot_event_lifecycle_created ON autopilot_events (clip_autopilot_id, created_at);
CREATE INDEX ix_autopilot_event_type_created ON autopilot_events (event, created_at);
CREATE INDEX ix_autopilot_policies_workspace_id ON autopilot_policies (workspace_id);
CREATE INDEX ix_autopilot_retry_next_retry_at ON autopilot_retries (next_retry_at);
CREATE INDEX ix_autopilot_retry_policy_action ON autopilot_retries (policy_id, action);
CREATE INDEX ix_candidates_engagement_score ON candidates (engagement_score);
CREATE INDEX ix_candidates_processing_job_id ON candidates (processing_job_id);
CREATE INDEX ix_cleanup_events_clip_asset_id ON cleanup_events (clip_asset_id);
CREATE INDEX ix_cleanup_events_video_id ON cleanup_events (video_id);
CREATE INDEX ix_cleanup_events_workspace_id ON cleanup_events (workspace_id);
CREATE INDEX ix_clip_assets_candidate_id ON clip_assets (candidate_id);
CREATE INDEX ix_clip_assets_created_at ON clip_assets (created_at);
CREATE INDEX ix_clip_assets_quality_status ON clip_assets (quality_status);
CREATE INDEX ix_clip_assets_review_status ON clip_assets (review_status);
CREATE INDEX ix_clip_autopilot_policy_state ON clip_autopilots (policy_id, state);
CREATE INDEX ix_clip_autopilot_state_deadline ON clip_autopilots (state, review_deadline_at);
CREATE INDEX ix_clip_autopilots_score_id ON clip_autopilots (score_id);
CREATE INDEX ix_clip_scores_asset_created ON clip_scores (clip_asset_id, created_at);
CREATE INDEX ix_clip_scores_candidate_id ON clip_scores (candidate_id);
CREATE INDEX ix_clip_scores_candidate_stage_created ON clip_scores (candidate_id, scoring_stage, created_at);
CREATE INDEX ix_clip_scores_created_at ON clip_scores (created_at);
CREATE INDEX ix_clip_scores_eligibility_status ON clip_scores (eligibility_status);
CREATE INDEX ix_clip_scores_overall_score ON clip_scores (overall_score);
CREATE INDEX ix_clip_scores_policy_id ON clip_scores (policy_id);
CREATE INDEX ix_content_rights_video_created ON content_rights_evidence (video_id, created_at);
CREATE INDEX ix_content_rights_workspace_video ON content_rights_evidence (workspace_id, video_id);
CREATE INDEX ix_destination_connections_workspace_id ON destination_connections (workspace_id);
CREATE INDEX ix_edit_lineage_parent_id ON edit_lineage (parent_id);
CREATE INDEX ix_edit_lineage_root_id ON edit_lineage (root_id);
CREATE INDEX ix_export_plans_destination_id ON export_plans (destination_id);
CREATE INDEX ix_metric_snapshots_clip_asset_id ON metric_snapshots (clip_asset_id);
CREATE INDEX ix_metric_snapshots_destination_id ON metric_snapshots (destination_id);
CREATE INDEX ix_metric_snapshots_plan_id ON metric_snapshots (plan_id);
CREATE INDEX ix_metric_snapshots_workspace_id ON metric_snapshots (workspace_id);
CREATE INDEX ix_operational_alerts_created_at ON operational_alerts (created_at);
CREATE INDEX ix_operational_alerts_workspace_id ON operational_alerts (workspace_id);
CREATE INDEX ix_panel_sessions_clip_asset_id ON panel_sessions (clip_asset_id);
CREATE INDEX ix_panel_sessions_created_at ON panel_sessions (created_at);
CREATE INDEX ix_panel_sessions_workspace_id ON panel_sessions (workspace_id);
CREATE INDEX ix_panel_votes_session_id ON panel_votes (session_id);
CREATE INDEX ix_plan_decisions_plan_id ON plan_decisions (plan_id);
CREATE INDEX ix_processing_jobs_created_at ON processing_jobs (created_at);
CREATE INDEX ix_processing_jobs_status ON processing_jobs (status);
CREATE INDEX ix_processing_jobs_video_id ON processing_jobs (video_id);
CREATE INDEX ix_publishing_handoff_policy_created ON publishing_handoffs (policy_id, created_at);
CREATE INDEX ix_publishing_handoff_workspace_created ON publishing_handoffs (workspace_id, created_at);
CREATE INDEX ix_quarantined_clips_clip_asset_id ON quarantined_clips (clip_asset_id);
CREATE INDEX ix_quarantined_clips_delete_after_at ON quarantined_clips (delete_after_at);
CREATE INDEX ix_quarantined_clips_workspace_id ON quarantined_clips (workspace_id);
CREATE INDEX ix_replenishment_runs_workspace_id ON replenishment_runs (workspace_id);
CREATE INDEX ix_review_decisions_clip_asset_id ON review_decisions (clip_asset_id);
CREATE INDEX ix_review_decisions_created_at ON review_decisions (created_at);
CREATE INDEX ix_scoring_policies_workspace_id ON scoring_policies (workspace_id);
CREATE INDEX ix_sources_batch ON source_entries (workspace_id, batch_id, row_number);
CREATE INDEX ix_sources_identity ON source_entries (workspace_id, identity);
CREATE INDEX ix_sources_video ON source_entries (workspace_id, video_id);
CREATE INDEX ix_videos_status ON videos (status);
CREATE INDEX ix_videos_workspace_id ON videos (workspace_id);
CREATE UNIQUE INDEX ix_workspaces_slug ON workspaces (slug);
CREATE UNIQUE INDEX uq_active_handoff_clip ON publishing_handoffs (clip_asset_id) WHERE withdrawn_at IS NULL;
CREATE UNIQUE INDEX uq_active_handoff_lifecycle ON publishing_handoffs (clip_autopilot_id) WHERE withdrawn_at IS NULL;
CREATE UNIQUE INDEX uq_autopilot_policy_active_workspace ON autopilot_policies (workspace_id) WHERE is_active = 1;
CREATE UNIQUE INDEX uq_clip_scores_final_identity ON clip_scores (clip_asset_id, policy_id) WHERE scoring_stage = 'final';
CREATE UNIQUE INDEX uq_clip_scores_preliminary_identity ON clip_scores (candidate_id, policy_id) WHERE scoring_stage = 'preliminary';
CREATE UNIQUE INDEX uq_scoring_policy_active_workspace ON scoring_policies (workspace_id) WHERE is_active = 1;
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL, 
	CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);
CREATE TABLE auto_sourcing_configs (
	workspace_id VARCHAR(36) NOT NULL, 
	enabled BOOLEAN DEFAULT 0 NOT NULL, 
	inactivity_days INTEGER DEFAULT 3 NOT NULL, 
	max_videos_per_run INTEGER DEFAULT 2 NOT NULL, 
	auto_approve_youtube_download BOOLEAN DEFAULT 0 NOT NULL, 
	auto_queue_clipping BOOLEAN DEFAULT 1 NOT NULL, 
	auto_record_rights BOOLEAN DEFAULT 0 NOT NULL, 
	target_platforms_json JSON NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (workspace_id), 
	CONSTRAINT ck_auto_sourcing_days CHECK (inactivity_days BETWEEN 1 AND 30), 
	CONSTRAINT ck_auto_sourcing_max_videos CHECK (max_videos_per_run BETWEEN 1 AND 10), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
);
CREATE TABLE auto_sourcing_runs (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	triggered_at DATETIME NOT NULL, 
	dry_run BOOLEAN DEFAULT 1 NOT NULL, 
	forced BOOLEAN DEFAULT 0 NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	inactivity_days INTEGER NOT NULL, 
	last_manual_source_at DATETIME, 
	elapsed_hours FLOAT, 
	seed_creators_json JSON NOT NULL, 
	discovered_videos_json JSON NOT NULL, 
	acquired_video_ids_json JSON NOT NULL, 
	queued_job_ids_json JSON NOT NULL, 
	rationale VARCHAR(500) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
);
CREATE TABLE "autopilot_events" (
	id VARCHAR(36) NOT NULL, 
	clip_autopilot_id VARCHAR(36) NOT NULL, 
	previous_state VARCHAR(30) NOT NULL, 
	new_state VARCHAR(30) NOT NULL, 
	event VARCHAR(40) NOT NULL, 
	actor VARCHAR(20) NOT NULL, 
	reason TEXT, 
	event_metadata JSON NOT NULL, 
	state_version INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_autopilot_event_state_changed CHECK (previous_state != new_state), 
	CONSTRAINT ck_autopilot_event_actor CHECK (actor IN ('human', 'automation', 'system')),
	CONSTRAINT uq_autopilot_event_lifecycle_version UNIQUE (clip_autopilot_id, state_version),
	CONSTRAINT ck_autopilot_event_event CHECK (event IN ('eligibility_passed', 'eligibility_failed', 'reevaluate', 'human_hold', 'human_release', 'human_release_approved', 'human_reject', 'human_reopen', 'human_approve', 'automatic_approve', 'request_handoff', 'handoff_completed', 'handoff_cancelled')),
	CONSTRAINT ck_autopilot_event_state_version CHECK (state_version >= 2), 
	CONSTRAINT ck_autopilot_event_new_state CHECK (new_state IN ('awaiting_eligibility', 'blocked', 'pending_review', 'held', 'rejected', 'approved', 'handoff_pending', 'queued')), 
	CONSTRAINT ck_autopilot_event_previous_state CHECK (previous_state IN ('awaiting_eligibility', 'blocked', 'pending_review', 'held', 'rejected', 'approved', 'handoff_pending', 'queued')), 
	CONSTRAINT ck_autopilot_event_transition CHECK ((event = 'eligibility_passed' AND actor = 'system' AND previous_state IN ('awaiting_eligibility', 'blocked') AND new_state = 'pending_review') OR (event = 'eligibility_failed' AND actor = 'system' AND previous_state IN ('awaiting_eligibility', 'blocked', 'pending_review') AND new_state = 'blocked') OR (event = 'reevaluate' AND actor = 'system' AND previous_state IN ('blocked') AND new_state = 'awaiting_eligibility') OR (event = 'human_hold' AND actor = 'human' AND previous_state IN ('approved', 'awaiting_eligibility', 'blocked', 'handoff_pending', 'pending_review') AND new_state = 'held') OR (event = 'human_release' AND actor = 'human' AND previous_state IN ('held') AND new_state = 'awaiting_eligibility') OR (event = 'human_reject' AND actor = 'human' AND previous_state IN ('awaiting_eligibility', 'blocked', 'held', 'pending_review') AND new_state = 'rejected') OR (event = 'human_reopen' AND actor = 'human' AND previous_state IN ('approved', 'handoff_pending', 'rejected') AND new_state = 'awaiting_eligibility') OR (event = 'human_approve' AND actor = 'human' AND previous_state IN ('awaiting_eligibility', 'blocked', 'pending_review') AND new_state = 'approved') OR (event = 'automatic_approve' AND actor = 'automation' AND previous_state IN ('pending_review') AND new_state = 'approved') OR (event = 'request_handoff' AND actor = 'system' AND previous_state IN ('approved') AND new_state = 'handoff_pending') OR (event = 'handoff_completed' AND actor = 'system' AND previous_state IN ('handoff_pending', 'queued') AND new_state = 'queued') OR (event = 'handoff_cancelled' AND actor = 'system' AND previous_state IN ('handoff_pending') AND new_state = 'approved') OR (event = 'human_release_approved' AND actor = 'human' AND previous_state IN ('held') AND new_state = 'approved') OR (event = 'human_reopen' AND actor = 'human' AND previous_state = 'queued' AND new_state = 'awaiting_eligibility')),
	FOREIGN KEY(clip_autopilot_id) REFERENCES clip_autopilots (id) ON DELETE CASCADE
);
CREATE TABLE autopilot_policies (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	version INTEGER NOT NULL, 
	configuration JSON NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_autopilot_policy_version CHECK (version >= 1), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE, 
	CONSTRAINT uq_autopilot_policy_workspace_version UNIQUE (workspace_id, version)
);
CREATE TABLE autopilot_retries (
	id VARCHAR(36) NOT NULL, 
	clip_asset_id VARCHAR(36) NOT NULL, 
	policy_id VARCHAR(36) NOT NULL, 
	action VARCHAR(30) NOT NULL, 
	last_outcome VARCHAR(20) NOT NULL, 
	consecutive_failures INTEGER NOT NULL, 
	last_attempted_at DATETIME NOT NULL, 
	next_retry_at DATETIME NOT NULL, 
	last_error TEXT NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(clip_asset_id) REFERENCES clip_assets (id) ON DELETE CASCADE, 
	FOREIGN KEY(policy_id) REFERENCES autopilot_policies (id) ON DELETE CASCADE, 
	CONSTRAINT uq_autopilot_retry_identity UNIQUE (clip_asset_id, policy_id, action), 
	CONSTRAINT ck_autopilot_retry_action CHECK (action IN ('enroll', 'automatic_approve')), 
	CONSTRAINT ck_autopilot_retry_outcome CHECK (last_outcome IN ('blocked', 'failed')), 
	CONSTRAINT ck_autopilot_retry_failures CHECK (consecutive_failures >= 1), 
	CONSTRAINT ck_autopilot_retry_timestamp_order CHECK (next_retry_at > last_attempted_at), 
	CONSTRAINT ck_autopilot_retry_error_length CHECK (length(last_error) <= 1000)
);
CREATE TABLE candidates (
	id VARCHAR(36) NOT NULL, 
	processing_job_id VARCHAR(36) NOT NULL, 
	attempt_number INTEGER NOT NULL, 
	source_candidate_id VARCHAR(100) NOT NULL, 
	start_seconds FLOAT NOT NULL, 
	end_seconds FLOAT NOT NULL, 
	title VARCHAR(500) NOT NULL, 
	hook TEXT, 
	summary TEXT, 
	reason TEXT, 
	engagement_score FLOAT NOT NULL, 
	duration_profile VARCHAR(50), 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_candidate_job_attempt_source UNIQUE (processing_job_id, attempt_number, source_candidate_id), 
	CONSTRAINT ck_candidate_start CHECK (start_seconds >= 0), 
	CONSTRAINT ck_candidate_end CHECK (end_seconds > start_seconds), 
	CONSTRAINT ck_candidate_score CHECK (engagement_score >= 1 AND engagement_score <= 100), 
	CONSTRAINT ck_candidate_attempt CHECK (attempt_number >= 1), 
	FOREIGN KEY(processing_job_id) REFERENCES processing_jobs (id) ON DELETE CASCADE
);
CREATE TABLE cleanup_events (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	executed_at DATETIME NOT NULL, 
	dry_run BOOLEAN NOT NULL, 
	artifact_type VARCHAR(32) NOT NULL, 
	video_id VARCHAR(36), 
	clip_asset_id VARCHAR(36), 
	relative_path VARCHAR(500) NOT NULL, 
	file_size_bytes INTEGER NOT NULL, 
	sha256 VARCHAR(64), 
	reason VARCHAR(200) NOT NULL, 
	status VARCHAR(24) NOT NULL, 
	tombstone_json JSON NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_cleanup_artifact_type CHECK (artifact_type IN ('intermediate_audio','original_video','published_clip')), 
	CONSTRAINT ck_cleanup_size CHECK (file_size_bytes >= 0), 
	CONSTRAINT ck_cleanup_status CHECK (status IN ('planned','deleted','skipped','missing')), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id), 
	FOREIGN KEY(video_id) REFERENCES videos (id), 
	FOREIGN KEY(clip_asset_id) REFERENCES clip_assets (id)
);
CREATE TABLE clip_assets (
	id VARCHAR(36) NOT NULL, 
	candidate_id VARCHAR(36) NOT NULL, 
	version INTEGER NOT NULL, 
	title VARCHAR(500) NOT NULL, 
	description TEXT, 
	hashtags JSON NOT NULL, 
	clip_path TEXT NOT NULL, 
	caption_path TEXT, 
	file_size_bytes BIGINT NOT NULL, 
	duration_seconds FLOAT NOT NULL, 
	width INTEGER NOT NULL, 
	height INTEGER NOT NULL, 
	video_codec VARCHAR(50) NOT NULL, 
	audio_codec VARCHAR(50) NOT NULL, 
	quality_status VARCHAR(30) NOT NULL, 
	quality_report JSON, 
	review_status VARCHAR(30) NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_clip_candidate_version UNIQUE (candidate_id, version), 
	CONSTRAINT ck_clip_version CHECK (version >= 1), 
	CONSTRAINT ck_clip_duration CHECK (duration_seconds > 0), 
	CONSTRAINT ck_clip_file_size CHECK (file_size_bytes > 0), 
	CONSTRAINT ck_clip_quality_status CHECK (quality_status IN ('passed', 'passed_with_warnings', 'failed')), 
	CONSTRAINT ck_clip_review_status CHECK (review_status IN ('not_ready', 'pending_review', 'approved', 'rejected')), 
	CONSTRAINT ck_clip_approval_quality CHECK (review_status != 'approved' OR quality_status IN ('passed', 'passed_with_warnings')), 
	FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
	UNIQUE (clip_path)
);
CREATE TABLE clip_autopilots (
	id VARCHAR(36) NOT NULL, 
	clip_asset_id VARCHAR(36) NOT NULL, 
	policy_id VARCHAR(36) NOT NULL, 
	score_id VARCHAR(36), 
	state VARCHAR(30) NOT NULL, 
	review_started_at DATETIME, 
	review_deadline_at DATETIME, 
	review_duration_minutes INTEGER, 
	human_hold_active BOOLEAN NOT NULL, 
	hold_reason TEXT, 
	held_at DATETIME, 
	approval_origin VARCHAR(20), 
	approved_at DATETIME, 
	blockers JSON NOT NULL, 
	handoff_at DATETIME, 
	state_version INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_clip_autopilot_hold_state CHECK ((state = 'held' AND human_hold_active = true AND held_at IS NOT NULL) OR (state != 'held' AND human_hold_active = false)), 
	CONSTRAINT ck_clip_autopilot_handoff_state CHECK ((state = 'queued' AND handoff_at IS NOT NULL) OR (state != 'queued' AND handoff_at IS NULL)), 
	CONSTRAINT ck_clip_autopilot_approval_origin CHECK (approval_origin IS NULL OR approval_origin IN ('human', 'automation')), 
	CONSTRAINT ck_clip_autopilot_pending_review CHECK (state != 'pending_review' OR (score_id IS NOT NULL AND review_deadline_at IS NOT NULL)), 
	CONSTRAINT ck_clip_autopilot_state CHECK (state IN ('awaiting_eligibility', 'blocked', 'pending_review', 'held', 'rejected', 'approved', 'handoff_pending', 'queued')), 
	CONSTRAINT ck_clip_autopilot_approved_state CHECK (state NOT IN ('approved', 'handoff_pending', 'queued') OR approved_at IS NOT NULL), 
	CONSTRAINT ck_clip_autopilot_approval_pair CHECK ((approval_origin IS NULL AND approved_at IS NULL) OR (approval_origin IS NOT NULL AND approved_at IS NOT NULL)), 
	CONSTRAINT ck_clip_autopilot_review_window CHECK ((review_started_at IS NULL AND review_deadline_at IS NULL AND review_duration_minutes IS NULL) OR (review_started_at IS NOT NULL AND review_deadline_at IS NOT NULL AND review_duration_minutes IS NOT NULL)), 
	CONSTRAINT ck_clip_autopilot_deadline_order CHECK (review_deadline_at IS NULL OR review_deadline_at > review_started_at), 
	CONSTRAINT ck_clip_autopilot_review_duration CHECK (review_duration_minutes IS NULL OR review_duration_minutes BETWEEN 1 AND 180), 
	CONSTRAINT ck_clip_autopilot_state_version CHECK (state_version >= 1), 
	FOREIGN KEY(clip_asset_id) REFERENCES clip_assets (id) ON DELETE CASCADE, 
	FOREIGN KEY(policy_id) REFERENCES autopilot_policies (id) ON DELETE RESTRICT, 
	FOREIGN KEY(score_id) REFERENCES clip_scores (id) ON DELETE RESTRICT, 
	CONSTRAINT uq_clip_autopilot_clip_asset UNIQUE (clip_asset_id)
);
CREATE TABLE clip_scores (
	id VARCHAR(36) NOT NULL, 
	candidate_id VARCHAR(36) NOT NULL, 
	clip_asset_id VARCHAR(36), 
	policy_id VARCHAR(36) NOT NULL, 
	scoring_stage VARCHAR(30) NOT NULL, 
	engagement_score FLOAT, 
	virality_score FLOAT, 
	trending_score FLOAT, 
	views_score FLOAT, 
	retention_score FLOAT, 
	hook_score FLOAT, 
	audience_relevance_score FLOAT, 
	uniqueness_score FLOAT, 
	overall_score FLOAT, 
	confidence_score FLOAT, 
	evidence JSON NOT NULL, 
	reasoning TEXT, 
	eligibility_status VARCHAR(30) NOT NULL, 
	blockers JSON NOT NULL, 
	model_name VARCHAR(200), 
	scoring_engine_version VARCHAR(50) NOT NULL, 
	policy_snapshot JSON NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_clip_score_stage_asset CHECK ((scoring_stage = 'preliminary' AND clip_asset_id IS NULL) OR (scoring_stage = 'final' AND clip_asset_id IS NOT NULL)), 
	CONSTRAINT ck_clip_score_eligible_values CHECK (eligibility_status != 'eligible' OR (overall_score IS NOT NULL AND confidence_score IS NOT NULL)), 
	CONSTRAINT ck_clip_score_eligibility CHECK (eligibility_status IN ('pending', 'eligible', 'blocked', 'insufficient_evidence')), 
	CONSTRAINT ck_clip_score_stage CHECK (scoring_stage IN ('preliminary', 'final')), 
	CONSTRAINT ck_clip_score_audience_relevance_score_range CHECK (audience_relevance_score IS NULL OR (audience_relevance_score >= 0 AND audience_relevance_score <= 100)), 
	CONSTRAINT ck_clip_score_confidence_score_range CHECK (confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 100)), 
	CONSTRAINT ck_clip_score_engagement_score_range CHECK (engagement_score IS NULL OR (engagement_score >= 0 AND engagement_score <= 100)), 
	CONSTRAINT ck_clip_score_hook_score_range CHECK (hook_score IS NULL OR (hook_score >= 0 AND hook_score <= 100)), 
	CONSTRAINT ck_clip_score_overall_score_range CHECK (overall_score IS NULL OR (overall_score >= 0 AND overall_score <= 100)), 
	CONSTRAINT ck_clip_score_retention_score_range CHECK (retention_score IS NULL OR (retention_score >= 0 AND retention_score <= 100)), 
	CONSTRAINT ck_clip_score_trending_score_range CHECK (trending_score IS NULL OR (trending_score >= 0 AND trending_score <= 100)), 
	CONSTRAINT ck_clip_score_uniqueness_score_range CHECK (uniqueness_score IS NULL OR (uniqueness_score >= 0 AND uniqueness_score <= 100)), 
	CONSTRAINT ck_clip_score_views_score_range CHECK (views_score IS NULL OR (views_score >= 0 AND views_score <= 100)), 
	CONSTRAINT ck_clip_score_virality_score_range CHECK (virality_score IS NULL OR (virality_score >= 0 AND virality_score <= 100)), 
	FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
	FOREIGN KEY(clip_asset_id) REFERENCES clip_assets (id) ON DELETE CASCADE, 
	FOREIGN KEY(policy_id) REFERENCES scoring_policies (id) ON DELETE RESTRICT
);
CREATE TABLE content_profiles (
	workspace_id VARCHAR(36) NOT NULL, 
	category VARCHAR(80) DEFAULT 'Custom Niche' NOT NULL, 
	niche VARCHAR(200) DEFAULT 'General Short-Form' NOT NULL, 
	description TEXT DEFAULT '' NOT NULL, 
	status VARCHAR(20) DEFAULT 'active' NOT NULL, 
	seed_creators_json JSON NOT NULL, 
	seed_channels_json JSON NOT NULL, 
	keywords_json JSON NOT NULL, 
	min_clip_seconds INTEGER DEFAULT 30 NOT NULL, 
	max_clip_seconds INTEGER DEFAULT 90 NOT NULL, 
	max_clips_per_video INTEGER DEFAULT 5 NOT NULL, 
	selection_criteria TEXT DEFAULT '' NOT NULL, 
	watermark_handle VARCHAR(24), 
	framing_mode VARCHAR(20) DEFAULT 'blur_fill' NOT NULL, 
	caption_style VARCHAR(30) DEFAULT 'bold_yellow' NOT NULL, 
	audio_loudnorm BOOLEAN DEFAULT 1 NOT NULL, 
	daily_post_target INTEGER DEFAULT 3 NOT NULL, 
	review_mode VARCHAR(30) DEFAULT 'hybrid_autopilot' NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (workspace_id), 
	CONSTRAINT ck_profile_status CHECK (status IN ('active', 'paused', 'archived')), 
	CONSTRAINT ck_profile_min_clip CHECK (min_clip_seconds BETWEEN 10 AND 90), 
	CONSTRAINT ck_profile_max_clip CHECK (max_clip_seconds BETWEEN 15 AND 180), 
	CONSTRAINT ck_profile_clip_range CHECK (max_clip_seconds >= min_clip_seconds), 
	CONSTRAINT ck_profile_max_clips CHECK (max_clips_per_video BETWEEN 1 AND 10), 
	CONSTRAINT ck_profile_daily_target CHECK (daily_post_target BETWEEN 1 AND 50), 
	CONSTRAINT ck_profile_framing_mode CHECK (framing_mode IN ('pad', 'blur_fill', 'smart_crop')), 
	CONSTRAINT ck_profile_caption_style CHECK (caption_style IN ('bold_yellow', 'clean_white', 'neon_cyan', 'minimal_lower')), 
	CONSTRAINT ck_profile_review_mode CHECK (review_mode IN ('human_review', 'hybrid_autopilot', 'full_autopilot')), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE
);
CREATE TABLE content_rights_evidence (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	video_id VARCHAR(36) NOT NULL, 
	basis VARCHAR(30) NOT NULL, 
	evidence_reference TEXT NOT NULL, 
	verified_by VARCHAR(200) NOT NULL, 
	verified_at DATETIME NOT NULL, 
	valid_from DATETIME, 
	expires_at DATETIME, 
	editing_allowed BOOLEAN NOT NULL, 
	redistribution_allowed BOOLEAN NOT NULL, 
	commercial_use_allowed BOOLEAN NOT NULL, 
	revoked BOOLEAN NOT NULL, 
	revoked_at DATETIME, 
	revocation_reason TEXT, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT, 
	FOREIGN KEY(video_id) REFERENCES videos (id) ON DELETE RESTRICT, 
	CONSTRAINT ck_content_rights_basis CHECK (basis IN ('owned', 'licensed', 'creator_permission', 'public_domain', 'unknown')), 
	CONSTRAINT ck_content_rights_reference CHECK (length(trim(evidence_reference)) BETWEEN 1 AND 2000), 
	CONSTRAINT ck_content_rights_verifier CHECK (length(trim(verified_by)) BETWEEN 1 AND 200), 
	CONSTRAINT ck_content_rights_validity CHECK (valid_from IS NULL OR expires_at IS NULL OR expires_at > valid_from), 
	CONSTRAINT ck_content_rights_verification_time CHECK (verified_at <= created_at), 
	CONSTRAINT ck_content_rights_boolean_values CHECK (editing_allowed IN (0, 1) AND redistribution_allowed IN (0, 1) AND commercial_use_allowed IN (0, 1) AND revoked IN (0, 1)), 
	CONSTRAINT ck_content_rights_revocation CHECK ((revoked = false AND revoked_at IS NULL AND revocation_reason IS NULL) OR (revoked = true AND revoked_at IS NOT NULL AND revoked_at >= created_at AND revocation_reason IS NOT NULL AND length(trim(revocation_reason)) BETWEEN 1 AND 2000))
);
CREATE TABLE delivery_events (
	id VARCHAR(36) NOT NULL, 
	plan_id VARCHAR(36) NOT NULL, 
	sequence INTEGER NOT NULL, 
	attempt INTEGER NOT NULL, 
	state VARCHAR(24) NOT NULL, 
	recorded_at DATETIME NOT NULL, 
	retry_after DATETIME, 
	remote_id VARCHAR(200), media_sha256 VARCHAR(64),
	PRIMARY KEY (id), 
	CONSTRAINT uq_delivery_sequence UNIQUE (plan_id, sequence), 
	FOREIGN KEY(plan_id) REFERENCES export_plans (id)
);
CREATE TABLE destination_connections (
	destination_id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	platform VARCHAR(32) NOT NULL, 
	status VARCHAR(24) DEFAULT 'disconnected' NOT NULL, 
	external_account_id VARCHAR(200), 
	credential_ref VARCHAR(255), 
	granted_scopes_json JSON NOT NULL, 
	brand_handle VARCHAR(100), 
	last_verified_at DATETIME, 
	last_error VARCHAR(300), 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (destination_id), 
	CONSTRAINT ck_dest_conn_status CHECK (status IN ('disconnected','connected','revoked','error')), 
	FOREIGN KEY(destination_id) REFERENCES destinations (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
);
CREATE TABLE destinations (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	platform VARCHAR(32) NOT NULL, 
	handle VARCHAR(100) NOT NULL, 
	timezone_name VARCHAR(80) NOT NULL, 
	daily_limit INTEGER NOT NULL, 
	spacing_minutes INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_destination UNIQUE (workspace_id, platform, handle), 
	CONSTRAINT ck_destination_limit CHECK (daily_limit BETWEEN 1 AND 1000), 
	CONSTRAINT ck_destination_spacing CHECK (spacing_minutes BETWEEN 1 AND 1440), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
);
CREATE TABLE edit_lineage (
	clip_id VARCHAR(36) NOT NULL,
	parent_id VARCHAR(36) NOT NULL,
	root_id VARCHAR(36) NOT NULL,
	request_key VARCHAR(64) NOT NULL,
	settings JSON NOT NULL,
	PRIMARY KEY (clip_id),
	FOREIGN KEY(clip_id) REFERENCES clip_assets (id),
	FOREIGN KEY(parent_id) REFERENCES clip_assets (id),
	FOREIGN KEY(root_id) REFERENCES clip_assets (id),
	UNIQUE (request_key)
);
CREATE TABLE export_plans (
	id VARCHAR(36) NOT NULL, 
	destination_id VARCHAR(36) NOT NULL, 
	handoff_id VARCHAR(36) NOT NULL, 
	planned_at DATETIME NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_export_destination_handoff UNIQUE (destination_id, handoff_id), 
	CONSTRAINT ck_export_status CHECK (status IN ('planned','cancelled')), 
	FOREIGN KEY(destination_id) REFERENCES destinations (id), 
	FOREIGN KEY(handoff_id) REFERENCES publishing_handoffs (id)
);
CREATE TABLE lifecycle_settings (
	workspace_id VARCHAR(36) NOT NULL, 
	idle_hours INTEGER NOT NULL, 
	original_days INTEGER NOT NULL, 
	clip_days INTEGER NOT NULL, 
	audio_days INTEGER NOT NULL, 
	version INTEGER NOT NULL, 
	last_activity DATETIME, automatic_cleanup BOOLEAN DEFAULT 1 NOT NULL, cleanup_frequency VARCHAR(20) DEFAULT 'daily' NOT NULL, 
	PRIMARY KEY (workspace_id), 
	CONSTRAINT ck_refill_idle CHECK (idle_hours BETWEEN 24 AND 36), 
	CONSTRAINT ck_lifecycle_days CHECK (original_days > 0 AND clip_days > 0 AND audio_days > 0), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
);
CREATE TABLE metric_snapshots (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	plan_id VARCHAR(36) NOT NULL, 
	destination_id VARCHAR(36) NOT NULL, 
	clip_asset_id VARCHAR(36) NOT NULL, 
	platform VARCHAR(32) NOT NULL, 
	remote_id VARCHAR(200) NOT NULL, 
	niche VARCHAR(120), 
	observed_at DATETIME NOT NULL, 
	views INTEGER, 
	likes INTEGER, 
	comments INTEGER, 
	shares INTEGER, 
	watch_time_seconds FLOAT, 
	retention_pct FLOAT, 
	source VARCHAR(32) DEFAULT 'provider_api' NOT NULL, 
	recorded_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_metric_snapshot_plan_time UNIQUE (plan_id, observed_at), 
	CONSTRAINT ck_metric_views CHECK (views IS NULL OR views >= 0), 
	CONSTRAINT ck_metric_likes CHECK (likes IS NULL OR likes >= 0), 
	CONSTRAINT ck_metric_comments CHECK (comments IS NULL OR comments >= 0), 
	CONSTRAINT ck_metric_shares CHECK (shares IS NULL OR shares >= 0), 
	CONSTRAINT ck_metric_watch_time CHECK (watch_time_seconds IS NULL OR watch_time_seconds >= 0), 
	CONSTRAINT ck_metric_retention CHECK (retention_pct IS NULL OR (retention_pct >= 0 AND retention_pct <= 100)), 
	CONSTRAINT ck_metric_source CHECK (source IN ('provider_api','operator_verified')), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id), 
	FOREIGN KEY(plan_id) REFERENCES export_plans (id), 
	FOREIGN KEY(destination_id) REFERENCES destinations (id), 
	FOREIGN KEY(clip_asset_id) REFERENCES clip_assets (id)
);
CREATE TABLE operational_alerts (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	severity VARCHAR(16) DEFAULT 'warning' NOT NULL, 
	category VARCHAR(64) NOT NULL, 
	message VARCHAR(500) NOT NULL, 
	acknowledged_at DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_operational_alert_severity CHECK (severity IN ('info','warning','critical')), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
);
CREATE TABLE panel_sessions (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	clip_asset_id VARCHAR(36) NOT NULL, 
	platform VARCHAR(32) NOT NULL, 
	judge_mode VARCHAR(24) DEFAULT 'heuristic_local' NOT NULL, 
	panel_size INTEGER DEFAULT '5' NOT NULL, 
	nomination_threshold FLOAT DEFAULT '60.0' NOT NULL, 
	min_avg_score FLOAT DEFAULT '65.0' NOT NULL, 
	yes_votes INTEGER DEFAULT '0' NOT NULL, 
	no_votes INTEGER DEFAULT '0' NOT NULL, 
	approval_pct FLOAT DEFAULT '0.0' NOT NULL, 
	average_score FLOAT DEFAULT '0.0' NOT NULL, 
	verdict VARCHAR(24) NOT NULL, 
	human_override_verdict VARCHAR(24), 
	human_override_reason VARCHAR(500), 
	human_override_at DATETIME, 
	summary VARCHAR(500) NOT NULL, 
	created_at DATETIME NOT NULL, vision_model VARCHAR(100), media_sha256 VARCHAR(64), 
	PRIMARY KEY (id), 
	CONSTRAINT ck_panel_judge_mode CHECK (judge_mode IN ('openai_ai','heuristic_local','hybrid')), 
	CONSTRAINT ck_panel_verdict CHECK (verdict IN ('nominated','quarantined')), 
	CONSTRAINT ck_panel_override_verdict CHECK (human_override_verdict IS NULL OR human_override_verdict IN ('nominated','quarantined')), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id), 
	FOREIGN KEY(clip_asset_id) REFERENCES clip_assets (id)
);
CREATE TABLE panel_votes (
	id VARCHAR(36) NOT NULL, 
	session_id VARCHAR(36) NOT NULL, 
	judge_type VARCHAR(16) DEFAULT 'ai_persona' NOT NULL, 
	persona_id VARCHAR(64) NOT NULL, 
	persona_name VARCHAR(100) NOT NULL, 
	persona_role VARCHAR(160) NOT NULL, 
	vote VARCHAR(16) NOT NULL, 
	score FLOAT NOT NULL, 
	hook_reaction VARCHAR(200) NOT NULL, 
	critique VARCHAR(500) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_panel_vote_type CHECK (judge_type IN ('ai_persona','human')), 
	CONSTRAINT ck_panel_vote_choice CHECK (vote IN ('nominate','pass')), 
	CONSTRAINT ck_panel_vote_score CHECK (score >= 0 AND score <= 100), 
	FOREIGN KEY(session_id) REFERENCES panel_sessions (id) ON DELETE CASCADE
);
CREATE TABLE plan_decisions (
	id INTEGER NOT NULL,
	plan_id VARCHAR(36) NOT NULL,
	state VARCHAR(32) NOT NULL,
	recorded_at DATETIME NOT NULL,
	reason TEXT NOT NULL,
	snapshot JSON NOT NULL,
	post_key VARCHAR(512),
	PRIMARY KEY (id),
	FOREIGN KEY(plan_id) REFERENCES export_plans (id),
	UNIQUE (post_key)
);
CREATE TABLE processing_jobs (
	id VARCHAR(36) NOT NULL, 
	video_id VARCHAR(36) NOT NULL, 
	status VARCHAR(30) NOT NULL, 
	current_stage VARCHAR(50) NOT NULL, 
	progress INTEGER NOT NULL, 
	max_clips INTEGER NOT NULL, 
	language VARCHAR(10), 
	attempt_count INTEGER NOT NULL, 
	error_message TEXT, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	started_at DATETIME, 
	finished_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_processing_job_progress CHECK (progress >= 0 AND progress <= 100), 
	CONSTRAINT ck_processing_job_max_clips CHECK (max_clips >= 1 AND max_clips <= 10), 
	CONSTRAINT ck_processing_job_attempt_count CHECK (attempt_count >= 0), 
	CONSTRAINT ck_processing_job_status CHECK (status IN ('queued', 'running', 'completed', 'failed', 'interrupted')), 
	FOREIGN KEY(video_id) REFERENCES videos (id) ON DELETE CASCADE
);
CREATE TABLE "publishing_handoffs" (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	clip_asset_id VARCHAR(36) NOT NULL, 
	clip_autopilot_id VARCHAR(36) NOT NULL, 
	policy_id VARCHAR(36) NOT NULL, 
	score_id VARCHAR(36) NOT NULL, 
	review_decision_id VARCHAR(36) NOT NULL, 
	approval_event_id VARCHAR(36) NOT NULL, 
	approval_origin VARCHAR(20) NOT NULL, 
	approved_at DATETIME NOT NULL, 
	lifecycle_version INTEGER NOT NULL, 
	policy_snapshot JSON NOT NULL, 
	readiness_snapshot JSON NOT NULL, 
	created_at DATETIME NOT NULL, 
	withdrawn_at DATETIME,
	PRIMARY KEY (id), 
	CONSTRAINT ck_publishing_handoff_timestamp_order CHECK (created_at >= approved_at),
	CONSTRAINT uq_publishing_handoff_approval_event UNIQUE (approval_event_id), 
	CONSTRAINT ck_publishing_handoff_approval_origin CHECK (approval_origin IN ('human', 'automation')), 
	CONSTRAINT ck_publishing_handoff_lifecycle_version CHECK (lifecycle_version >= 2), 
	CONSTRAINT uq_publishing_handoff_review UNIQUE (review_decision_id),
	FOREIGN KEY(policy_id) REFERENCES autopilot_policies (id) ON DELETE RESTRICT,
	FOREIGN KEY(clip_autopilot_id) REFERENCES clip_autopilots (id) ON DELETE RESTRICT,
	FOREIGN KEY(review_decision_id) REFERENCES review_decisions (id) ON DELETE RESTRICT,
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT,
	FOREIGN KEY(score_id) REFERENCES clip_scores (id) ON DELETE RESTRICT,
	FOREIGN KEY(approval_event_id) REFERENCES autopilot_events (id) ON DELETE RESTRICT,
	FOREIGN KEY(clip_asset_id) REFERENCES clip_assets (id) ON DELETE RESTRICT
);
CREATE TABLE quarantined_clips (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	clip_asset_id VARCHAR(36) NOT NULL, 
	panel_session_id VARCHAR(36), 
	original_clip_path VARCHAR(500) NOT NULL, 
	quarantine_clip_path VARCHAR(500) NOT NULL, 
	original_caption_path VARCHAR(500), 
	quarantine_caption_path VARCHAR(500), 
	file_size_bytes INTEGER DEFAULT '0' NOT NULL, 
	sha256 VARCHAR(64), 
	reason VARCHAR(500) NOT NULL, 
	status VARCHAR(24) DEFAULT 'quarantined' NOT NULL, 
	quarantined_at DATETIME NOT NULL, 
	delete_after_at DATETIME NOT NULL, 
	restored_at DATETIME, 
	purged_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_quarantine_status CHECK (status IN ('quarantined','restored','purged')), 
	CONSTRAINT ck_quarantine_size CHECK (file_size_bytes >= 0), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id), 
	FOREIGN KEY(clip_asset_id) REFERENCES clip_assets (id), 
	FOREIGN KEY(panel_session_id) REFERENCES panel_sessions (id)
);
CREATE TABLE replenishment_runs (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	triggered_at DATETIME NOT NULL, 
	dry_run BOOLEAN NOT NULL, 
	status VARCHAR(24) NOT NULL, 
	idle_hours INTEGER NOT NULL, 
	last_activity_at DATETIME, 
	blockers_json JSON NOT NULL, 
	selected_video_id VARCHAR(36), 
	created_job_id VARCHAR(36), 
	rationale VARCHAR(500) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_replenishment_status CHECK (status IN ('blocked','no_candidates','previewed','enqueued')), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id), 
	FOREIGN KEY(selected_video_id) REFERENCES videos (id), 
	FOREIGN KEY(created_job_id) REFERENCES processing_jobs (id)
);
CREATE TABLE review_decisions (
	id VARCHAR(36) NOT NULL, 
	clip_asset_id VARCHAR(36) NOT NULL, 
	decision VARCHAR(30) NOT NULL, 
	previous_status VARCHAR(30) NOT NULL, 
	reviewer_type VARCHAR(30) NOT NULL, 
	reviewer_identifier VARCHAR(100), 
	reason TEXT, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_review_decision CHECK (decision IN ('approved', 'rejected', 'reopened')), 
	CONSTRAINT ck_review_reviewer_type CHECK (reviewer_type IN ('human', 'automation')), 
	FOREIGN KEY(clip_asset_id) REFERENCES clip_assets (id) ON DELETE CASCADE
);
CREATE TABLE scoring_policies (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	version INTEGER NOT NULL, 
	weights JSON NOT NULL, 
	thresholds JSON NOT NULL, 
	minimum_overall_score FLOAT NOT NULL, 
	minimum_confidence FLOAT NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_scoring_policy_confidence CHECK (minimum_confidence >= 0 AND minimum_confidence <= 100), 
	CONSTRAINT ck_scoring_policy_overall CHECK (minimum_overall_score >= 0 AND minimum_overall_score <= 100), 
	CONSTRAINT ck_scoring_policy_version CHECK (version >= 1), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE, 
	CONSTRAINT uq_scoring_policy_workspace_version UNIQUE (workspace_id, version)
);
CREATE TABLE source_entries (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	video_id VARCHAR(36), 
	batch_id VARCHAR(36) NOT NULL, 
	row_number INTEGER NOT NULL, 
	method VARCHAR(24) NOT NULL, 
	platform VARCHAR(40), 
	identity VARCHAR(512), 
	creator VARCHAR(200), 
	niche VARCHAR(200), 
	status VARCHAR(32) NOT NULL, 
	detail VARCHAR(300) NOT NULL, 
	duplicate_of VARCHAR(36), 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id), 
	FOREIGN KEY(video_id) REFERENCES videos (id) ON DELETE SET NULL, 
	FOREIGN KEY(duplicate_of) REFERENCES source_entries (id)
);
CREATE TABLE source_observations (
	id VARCHAR(36) NOT NULL, 
	video_id VARCHAR(36) NOT NULL, 
	kind VARCHAR(32) NOT NULL, 
	version INTEGER NOT NULL, 
	citation VARCHAR(100) NOT NULL, 
	description VARCHAR(800) NOT NULL, 
	observed_at DATETIME NOT NULL, 
	expires_at DATETIME NOT NULL, 
	recorded_at DATETIME NOT NULL, 
	withdrawn_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_source_observation UNIQUE (video_id, kind, version), 
	FOREIGN KEY(video_id) REFERENCES videos (id)
);
CREATE TABLE source_protection (
	video_id VARCHAR(36) NOT NULL, 
	pinned BOOLEAN NOT NULL, 
	changed_at DATETIME NOT NULL, 
	PRIMARY KEY (video_id), 
	FOREIGN KEY(video_id) REFERENCES videos (id)
);
CREATE TABLE staged_media (
	plan_id VARCHAR(36) NOT NULL,
	media_sha256 VARCHAR(64) NOT NULL,
	location_hash VARCHAR(64) NOT NULL,
	object_key VARCHAR(256) NOT NULL,
	issued_at DATETIME NOT NULL,
	expires_at DATETIME,
	scheduled_at DATETIME NOT NULL,
	PRIMARY KEY (plan_id),
	FOREIGN KEY(plan_id) REFERENCES export_plans (id)
);
CREATE TABLE videos (
	id VARCHAR(36) NOT NULL, 
	workspace_id VARCHAR(36) NOT NULL, 
	original_filename VARCHAR(500) NOT NULL, 
	stored_filename VARCHAR(500) NOT NULL, 
	file_size_bytes INTEGER NOT NULL, 
	mime_type VARCHAR(100), 
	duration_seconds FLOAT, 
	source_type VARCHAR(50) NOT NULL, 
	status VARCHAR(50) NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE CASCADE, 
	UNIQUE (stored_filename)
);
CREATE TABLE worker_heartbeats (
	worker_name VARCHAR(32) NOT NULL, 
	status VARCHAR(20) DEFAULT 'healthy' NOT NULL, 
	pid INTEGER, 
	last_seen_at DATETIME NOT NULL, 
	last_cycle_ms INTEGER DEFAULT '0' NOT NULL, 
	items_processed INTEGER DEFAULT '0' NOT NULL, 
	last_error VARCHAR(500), 
	metadata_json JSON NOT NULL, 
	PRIMARY KEY (worker_name), 
	CONSTRAINT ck_worker_heartbeat_name CHECK (worker_name IN ('processing','autopilot','delivery','lifecycle','supervisor')), 
	CONSTRAINT ck_worker_heartbeat_status CHECK (status IN ('healthy','degraded','error','stopped'))
);
CREATE TABLE workspaces (
	id VARCHAR(36) NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	slug VARCHAR(200) NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
