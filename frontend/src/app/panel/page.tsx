"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { apiRequest } from "@/lib/api/client";
import { useRecentClips } from "@/hooks/use-dashboard";
import { formatBytes, formatStatus } from "@/utils/format";

const PLATFORMS = [
  "YouTube Shorts",
  "Instagram Reels",
  "TikTok",
  "Facebook Reels",
  "X",
  "Threads",
] as const;

type PanelVote = {
  id: string;
  judge_type: string;
  persona_id: string;
  persona_name: string;
  persona_role: string;
  vote: "nominate" | "pass";
  score: number;
  hook_reaction: string;
  critique: string;
  created_at: string;
};

type PanelSession = {
  id: string;
  clip_asset_id: string;
  clip_title: string | null;
  platform: string;
  judge_mode: string;
  panel_size: number;
  nomination_threshold: number;
  min_avg_score: number;
  yes_votes: number;
  no_votes: number;
  approval_pct: number;
  average_score: number;
  verdict: "nominated" | "quarantined";
  vision_winner: boolean;
  effective_verdict: "nominated" | "quarantined";
  human_override_verdict: string | null;
  human_override_reason: string | null;
  summary: string;
  created_at: string;
  votes: PanelVote[];
};

type QuarantineItem = {
  id: string;
  clip_asset_id: string;
  clip_title: string | null;
  status: string;
  reason: string;
  file_size_bytes: number;
  quarantine_clip_path: string;
  quarantined_at: string;
  delete_after_at: string;
  days_remaining: number;
  expired: boolean;
};

type PersonaInfo = {
  persona_id: string;
  name: string;
  role: string;
  focus: string;
  ideal_duration_seconds: [number, number];
};

const field = "mt-1 w-full rounded-lg border border-zinc-700 bg-zinc-950 p-2 text-sm text-zinc-100";
const primaryBtn =
  "rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-500 disabled:opacity-40";

export default function TestCrowdPage() {
  const client = useQueryClient();
  const [selectedClipId, setSelectedClipId] = useState("");
  const [platform, setPlatform] = useState<(typeof PLATFORMS)[number]>("YouTube Shorts");
  const [thresholdPct, setThresholdPct] = useState(60);
  const [minAvgScore, setMinAvgScore] = useState(65);
  const [autoQuarantine, setAutoQuarantine] = useState(true);
  const [rosterPlatform, setRosterPlatform] = useState<(typeof PLATFORMS)[number]>("YouTube Shorts");

  const clips = useRecentClips();
  const controls = useQuery({
    queryKey: ["worker-controls"],
    refetchInterval: 15000,
    queryFn: ({ signal }) => apiRequest<Record<string, boolean>>("/panel/controls", { signal }),
  });
  const toggle = useMutation({
    mutationFn: (body: { target: string; paused: boolean }) =>
      apiRequest<Record<string, boolean>>("/panel/controls", {
        method: "POST", body: JSON.stringify(body),
      }),
    onSettled: () => client.invalidateQueries({ queryKey: ["worker-controls"] }),
  });
  const shortlist = useQuery({
    queryKey: ["shortlist", platform],
    refetchInterval: 60000,
    queryFn: ({ signal }) => apiRequest<{ destinations: {
      destination_id: string; handle: string; timezone: string; remaining: number; daily_limit: number;
      picks: { clip_id: string; title: string; approval: number; average: number }[];
    }[] }>(`/panel/shortlist?platform=${encodeURIComponent(platform)}`, { signal }),
  });
  const sessions = useQuery({
    queryKey: ["panel-sessions",platform],
    refetchInterval: 30000,
    queryFn: ({ signal }) =>
      apiRequest<{ sessions: PanelSession[]; nominated_clip_ids: string[] }>(`/panel/sessions?platform=${encodeURIComponent(platform)}&limit=100`, { signal }),
  });
  const quarantine = useQuery({
    queryKey: ["panel-quarantine"],
    refetchInterval: 30000,
    queryFn: ({ signal }) =>
      apiRequest<{ retention_days: number; active_count: number; quarantined_bytes: number; items: QuarantineItem[] }>(
        "/panel/quarantine",
        { signal },
      ),
  });
  const personas = useQuery({
    queryKey: ["panel-personas"],
    queryFn: ({ signal }) =>
      apiRequest<{ platforms: Record<string, PersonaInfo[]> }>("/panel/personas", { signal }),
  });

  const invalidateAll = () =>
    Promise.all([
      client.invalidateQueries({ queryKey: ["shortlist"] }),
      client.invalidateQueries({ queryKey: ["panel-sessions"] }),
      client.invalidateQueries({ queryKey: ["panel-quarantine"] }),
      client.invalidateQueries({ queryKey: ["clips"] }),
      client.invalidateQueries({ queryKey: ["clip-library"] }),
    ]);

  const runPanel = useMutation({
    mutationFn: (clipId: string) =>
      apiRequest<PanelSession>(`/panel/clips/${clipId}/judge`, {
        method: "POST",
        body: JSON.stringify({
          platform,
          engine: "ollama",
          nomination_threshold: thresholdPct,
          min_avg_score: minAvgScore,
          auto_quarantine: autoQuarantine,
        }),
      }),
    onSettled: invalidateAll,
  });

  const castDecision = useMutation({
    mutationFn: ({ sessionId, body }: { sessionId: string; body: object }) =>
      apiRequest<PanelSession>(`/panel/sessions/${sessionId}/vote`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSettled: invalidateAll,
  });

  const restoreClip = useMutation({
    mutationFn: (clipId: string) =>
      apiRequest(`/panel/quarantine/${clipId}/restore`, { method: "POST" }),
    onSettled: invalidateAll,
  });

  const purgePreview = useMutation({
    mutationFn: (dryRun: boolean) =>
      apiRequest<{ eligible_count: number; purged_count: number; eligible_bytes: number; dry_run: boolean }>(
        "/panel/quarantine/purge",
        { method: "POST", body: JSON.stringify({ dry_run: dryRun }) },
      ),
    onSettled: invalidateAll,
  });

  const availableClips = clips.data?.clips ?? [];
  const activeClipId = selectedClipId || availableClips[0]?.clip_id || "";

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-3xl font-bold">Test Crowd Judges & 30-Day Quarantine</h1>
        <p className="mt-2 text-sm text-zinc-400">
          Five simulated viewers judge each platform separately.
          Local vision samples three frames and available transcript text. At least three nominations, the score threshold, rights and approval are required before publishing. Quarantine protects files for at least 30 days.
        </p>
      </div>

      <section className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
        <h2 className="text-lg font-semibold">Worker controls</h2>
        <p className="text-sm text-zinc-400">Pauses apply to new work on this host. In-flight tasks can finish. Resuming clears a pause without starting workers or granting publishing access.</p>
        <div className="flex flex-wrap gap-2">
          {Object.entries(controls.data ?? {}).map(([target, paused]) => (
            <button key={target} disabled={toggle.isPending || !!controls.error}
              className={`rounded-lg border px-3 py-2 text-sm disabled:opacity-50 ${paused ? "border-amber-600 text-amber-300" : "border-zinc-600 hover:bg-zinc-800"}`}
              onClick={() => {
                if (!paused || window.confirm(`Clear the pause for ${target}? Enabled workers may resume immediately.`))
                  toggle.mutate({ target, paused: !paused });
              }}>
              {paused ? "Resume" : "Pause"} {target}
            </button>
          ))}
        </div>
        {controls.data?.publishing && <p role="status" className="text-amber-300">Publishing is paused across all platforms.</p>}
        {(controls.error || toggle.error) && <p role="alert">Could not verify worker controls. Check the local backend.</p>}
      </section>

      <section className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
        <h2 className="text-lg font-semibold">Today’s shortlist · {platform}</h2>
        <p className="text-sm text-zinc-400">Approved handoffs ranked by votes, average score and virality. One pick per source. Check spacing, rights and availability in <Link className="text-indigo-300" href="/schedule">Schedule</Link> before posting.</p>
        {shortlist.error && <p role="alert">Shortlist unavailable.</p>}
        {shortlist.data?.destinations.length === 0 && <p>No destination configured for this platform.</p>}
        {shortlist.data?.destinations.map((dest) => (
          <div key={dest.destination_id} className="space-y-2 text-sm">
            <h3 className="font-semibold">{dest.handle} · {dest.remaining} of {dest.daily_limit} daily slots left · {dest.timezone}</h3>
            {dest.picks.length === 0 && <p className="text-zinc-400">No additional picks for today.</p>}
            <ol className="list-inside list-decimal">
              {dest.picks.map((pick) => <li key={pick.clip_id}>{pick.title} · {pick.approval}% approval · {pick.average}/100</li>)}
            </ol>
          </div>
        ))}
      </section>

      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
        <h2 className="text-lg font-semibold">Convene a Test Crowd Panel</h2>
        {!availableClips.length ? (
          <p className="text-sm text-zinc-400">
            No clips available yet. <Link href="/sources" className="text-indigo-300">Upload and process a video →</Link>
          </p>
        ) : (
          <form
            className="grid gap-4 text-sm md:grid-cols-2 lg:grid-cols-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (activeClipId) runPanel.mutate(activeClipId);
            }}
          >
            <label className="lg:col-span-2">
              Clip to judge
              <select
                className={field}
                value={activeClipId}
                onChange={(e) => setSelectedClipId(e.target.value)}
              >
                {availableClips.map((c) => (
                  <option key={c.clip_id} value={c.clip_id}>
                    {c.title} ({Math.round(c.duration_seconds)}s · {formatStatus(c.quality_status)})
                  </option>
                ))}
              </select>
            </label>
            <label>
              Target community test crowd
              <select
                className={field}
                value={platform}
                onChange={(e) => setPlatform(e.target.value as (typeof PLATFORMS)[number])}
              >
                {PLATFORMS.map((p) => (
                  <option key={p} value={p}>{p}</option>
                ))}
              </select>
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label>
                Min approval %
                <input
                  type="number"
                  min={60}
                  max={100}
                  step={5}
                  value={thresholdPct}
                  onChange={(e) => setThresholdPct(Number(e.target.value))}
                  className={field}
                />
              </label>
              <label>
                Min avg score
                <input
                  type="number"
                  min={60}
                  max={95}
                  step={5}
                  value={minAvgScore}
                  onChange={(e) => setMinAvgScore(Number(e.target.value))}
                  className={field}
                />
              </label>
            </div>
            <label className="flex items-center gap-2 text-xs text-zinc-300 md:col-span-2 lg:col-span-3">
              <input
                type="checkbox"
                checked={autoQuarantine}
                onChange={(e) => setAutoQuarantine(e.target.checked)}
                className="h-4 w-4 accent-indigo-500"
              />
              <span>Automatically move below-threshold clips to the 30-day Quarantine folder (pinned clips & handoffs stay protected)</span>
            </label>
            <button type="submit" disabled={runPanel.isPending || !activeClipId} className={primaryBtn}>
              {runPanel.isPending ? "Panel judging…" : "Run Test Crowd Panel"}
            </button>
          </form>
        )}
        {runPanel.error && <p role="alert" className="text-sm text-red-300">{runPanel.error.message}</p>}
        {runPanel.data && (
          <p role="status" className={`text-sm ${runPanel.data.effective_verdict === "nominated" ? "text-emerald-300" : "text-amber-300"}`}>
            {runPanel.data.summary}
          </p>
        )}
      </section>

      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">Latest votes · {platform}</h2>
          <span className="text-xs text-zinc-400">
            {sessions.data?.nominated_clip_ids.length ?? 0} nominated clip(s)
          </span>
        </div>
        {sessions.error && <p role="alert" className="text-sm text-red-300">{sessions.error.message}</p>}
        {!sessions.data?.sessions.length ? (
          <p className="text-sm text-zinc-400">No judging sessions yet. Convene a panel above to test a clip against a platform crowd.</p>
        ) : (
          <div className="space-y-4">
            {[...sessions.data.sessions].sort((a,b)=>Number(b.vision_winner)-Number(a.vision_winner) || b.approval_pct-a.approval_pct || b.average_score-a.average_score).map((s) => {
              const nominated = s.vision_winner;
              return (
                <article key={s.id} className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-950 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="font-semibold text-zinc-100">
                        {s.clip_title ?? s.clip_asset_id} · <span className="text-indigo-300">{s.platform}</span>
                      </h3>
                      <p className="mt-0.5 text-xs text-zinc-400">
                        {s.yes_votes}/{s.panel_size} nominate ({s.approval_pct}%) · Avg score {s.average_score}/100 · Mode: {formatStatus(s.judge_mode)} · {new Date(s.created_at).toLocaleString()}
                      </p>
                    </div>
                    <span
                      className={`rounded-full border px-3 py-1 text-xs font-semibold uppercase ${
                        nominated
                          ? "border-emerald-700 bg-emerald-950/50 text-emerald-300"
                          : "border-amber-700 bg-amber-950/50 text-amber-300"
                      }`}
                    >
                      {nominated ? "Nominated" : s.effective_verdict === "nominated" ? "Review only" : "Below threshold or vetoed"}{s.human_override_verdict ? " (Human override)" : ""}
                    </span>
                  </div>

                  <p className="text-xs text-zinc-300">{s.summary}</p>

                  <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">
                    {s.votes.map((v) => (
                      <div key={v.id} className="rounded-lg border border-zinc-800 bg-zinc-900 p-3 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-zinc-100">{v.persona_name}</span>
                          <span
                            className={`rounded px-2 py-0.5 text-[10px] font-medium uppercase ${
                              v.vote === "nominate"
                                ? "bg-emerald-500/20 text-emerald-300"
                                : "bg-red-500/20 text-red-300"
                            }`}
                          >
                            {v.vote} · {v.score}
                          </span>
                        </div>
                        <p className="mt-1 text-[11px] text-zinc-500">{v.persona_role}</p>
                        <p className="mt-2 text-zinc-200">&ldquo;{v.hook_reaction}&rdquo;</p>
                        <p className="mt-1 text-zinc-400">{v.critique}</p>
                      </div>
                    ))}
                  </div>

                  <div className="flex flex-wrap items-center gap-2 pt-1 text-xs">
                    <button
                      disabled={castDecision.isPending}
                      onClick={() =>
                        castDecision.mutate({
                          sessionId: s.id,
                          body: {
                            override_verdict: "nominated",
                            override_reason: "Owner panel override: nominate",
                          },
                        })
                      }
                      className="rounded-lg border border-emerald-700 px-3 py-1.5 text-emerald-300 hover:bg-emerald-950/40 disabled:opacity-40"
                    >
                      Restore for review
                    </button>
                    <button
                      disabled={castDecision.isPending}
                      onClick={() =>
                        castDecision.mutate({
                          sessionId: s.id,
                          body: {
                            override_verdict: "quarantined",
                            override_reason: "Owner panel override: quarantine 30d",
                          },
                        })
                      }
                      className="rounded-lg border border-amber-700 px-3 py-1.5 text-amber-300 hover:bg-amber-950/40 disabled:opacity-40"
                    >
                      Human Override → Send to 30-Day Quarantine
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold">30-Day Quarantine Folder Bin</h2>
            <p className="mt-1 text-xs text-zinc-400">
              Clips moved to <code>storage/quarantine/</code> stay recoverable for at least 30 days. The cleanup worker removes eligible files only when deletion is enabled.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              disabled={purgePreview.isPending}
              onClick={() => purgePreview.mutate(true)}
              className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs hover:bg-zinc-800 disabled:opacity-40"
            >
              Preview expired purge (dry run)
            </button>
          </div>
        </div>

        {purgePreview.data && (
          <p role="status" className="text-xs text-emerald-300">
            Quarantine purge preview: {purgePreview.data.eligible_count} expired clip(s) past 30 days · {formatBytes(purgePreview.data.eligible_bytes)} reclaimable.
          </p>
        )}
        {restoreClip.error && <p role="alert" className="text-xs text-red-300">{restoreClip.error.message}</p>}

        {quarantine.data && (
          <p className="text-xs text-zinc-400">
            Active in quarantine: <strong className="text-zinc-200">{quarantine.data.active_count}</strong> clip(s) · {formatBytes(quarantine.data.quarantined_bytes)}
          </p>
        )}

        {!quarantine.data?.items.length ? (
          <p className="text-sm text-zinc-400">Quarantine folder is empty. Below-threshold clips will appear here with a 30-day countdown.</p>
        ) : (
          <div className="divide-y divide-zinc-800 text-sm">
            {quarantine.data.items.map((item) => (
              <div key={item.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div className="min-w-0">
                  <p className="font-medium text-zinc-100">{item.clip_title ?? item.clip_asset_id}</p>
                  <p className="mt-0.5 text-xs text-zinc-400">{item.reason}</p>
                  <p className="mt-0.5 text-xs text-amber-300">
                    {item.expired ? "Expired — eligible for purge" : `${item.days_remaining} days left until auto-delete`} · {formatBytes(item.file_size_bytes)} · Delete after {new Date(item.delete_after_at).toLocaleDateString()}
                  </p>
                </div>
                <button
                  disabled={restoreClip.isPending}
                  onClick={() => restoreClip.mutate(item.clip_asset_id)}
                  className="shrink-0 rounded-lg border border-indigo-600 px-3 py-1.5 text-xs font-medium text-indigo-300 hover:bg-indigo-950/50 disabled:opacity-40"
                >
                  Restore to Library
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      {personas.data && (
        <section className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-semibold">Community Panelist Roster</h2>
            <select
              value={rosterPlatform}
              onChange={(e) => setRosterPlatform(e.target.value as (typeof PLATFORMS)[number])}
              className="rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-xs text-zinc-100"
            >
              {PLATFORMS.map((p) => (
                <option key={p} value={p}>{p}</option>
              ))}
            </select>
          </div>
          <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
            {(personas.data.platforms[rosterPlatform] ?? []).map((p) => (
              <div key={p.persona_id} className="rounded-lg border border-zinc-800 bg-zinc-950 p-3 text-xs">
                <p className="font-semibold text-zinc-100">{p.name}</p>
                <p className="mt-1 text-zinc-400">{p.role}</p>
                <p className="mt-2 text-zinc-500">
                  Ideal runtime: {p.ideal_duration_seconds[0]}–{p.ideal_duration_seconds[1]}s · Focus: {formatStatus(p.focus)}
                </p>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
