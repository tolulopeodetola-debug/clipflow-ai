"""Platform-specific community test-crowd judge personas (5 panelists per platform)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class JudgePersona:
    persona_id: str
    platform: str
    name: str
    role: str
    focus: str
    ideal_min_sec: float
    ideal_max_sec: float
    strictness: float  # -6 to +6 offset on heuristic score
    hook_weight: float
    pacing_weight: float
    clarity_weight: float


PLATFORM_PERSONAS: dict[str, tuple[JudgePersona, ...]] = {
    "YouTube Shorts": (
        JudgePersona(
            "yt_retention_hawk", "YouTube Shorts", "Maya (Retention Hawk)",
            "Tracks 0–3s hook drop-off, seamless pacing, and rewatch value",
            "opening_hook", 18, 58, 3.0, 0.45, 0.35, 0.20,
        ),
        JudgePersona(
            "yt_algo_scout", "YouTube Shorts", "Devon (Shorts Feed Scout)",
            "Evaluates 30–60s sweet spot, title curiosity gap, and swipe-away risk",
            "duration_fit", 25, 60, 1.5, 0.35, 0.35, 0.30,
        ),
        JudgePersona(
            "yt_mobile_viewer", "YouTube Shorts", "Elena (Everyday Mobile Viewer)",
            "Tests instant standalone clarity without needing prior video context",
            "standalone_clarity", 15, 65, -1.0, 0.25, 0.30, 0.45,
        ),
        JudgePersona(
            "yt_subscriber_skeptic", "YouTube Shorts", "Marcus (Subscriber Skeptic)",
            "Demands real substance, zero filler, and authentic delivery before subscribing",
            "substance", 20, 60, 4.0, 0.30, 0.30, 0.40,
        ),
        JudgePersona(
            "yt_comment_spark", "YouTube Shorts", "Priya (Comment-Section Spark)",
            "Looks for strong takes, quotable lines, and debate-worthy payoffs",
            "discussion", 20, 65, 0.0, 0.40, 0.25, 0.35,
        ),
    ),
    "Instagram Reels": (
        JudgePersona(
            "ig_aesthetic_curator", "Instagram Reels", "Chloe (Aesthetic Curator)",
            "Judges visual polish, clean captions, framing balance, and feed appeal",
            "visual_polish", 15, 60, 2.5, 0.30, 0.30, 0.40,
        ),
        JudgePersona(
            "ig_dm_sharer", "Instagram Reels", "Jordan (DM Sharer)",
            "Asks 'would I immediately send this Reel to a friend in DMs?'",
            "shareability", 15, 55, 1.0, 0.45, 0.30, 0.25,
        ),
        JudgePersona(
            "ig_save_learner", "Instagram Reels", "Nadia (Save-for-Later Learner)",
            "Nominates actionable insights and frameworks worth bookmarking",
            "bookmark_value", 25, 75, 0.5, 0.25, 0.30, 0.45,
        ),
        JudgePersona(
            "ig_fast_scroller", "Instagram Reels", "Toby (Fast-Scroll Judge)",
            "Brutal 1.5-second thumb-stop test on opening hook and energy",
            "thumb_stop", 15, 45, 3.5, 0.55, 0.30, 0.15,
        ),
        JudgePersona(
            "ig_sound_off", "Instagram Reels", "Samira (Sound-Off Commuter)",
            "Watches muted first — verifies captions carry the full story clearly",
            "caption_clarity", 15, 60, -0.5, 0.25, 0.25, 0.50,
        ),
    ),
    "TikTok": (
        JudgePersona(
            "tt_fyp_stopper", "TikTok", "Zoe (FYP Scroll-Stopper)",
            "Zero patience for slow intros — demands an immediate pattern interrupt",
            "pattern_interrupt", 15, 55, 4.0, 0.55, 0.30, 0.15,
        ),
        JudgePersona(
            "tt_storytime_critic", "TikTok", "Kai (Storytime Critic)",
            "Evaluates setup → tension → payoff arc within short-form runtime",
            "narrative_arc", 25, 85, 1.0, 0.35, 0.35, 0.30,
        ),
        JudgePersona(
            "tt_trend_native", "TikTok", "Luna (Trend Native)",
            "Checks conversational authenticity, cultural fit, and anti-corporate feel",
            "authenticity", 15, 65, 0.5, 0.40, 0.30, 0.30,
        ),
        JudgePersona(
            "tt_stitch_reactor", "TikTok", "Dante (Stitch & Duet Reactor)",
            "Looks for spicy takes or bold claims viewers want to Stitch or debate",
            "reaction_trigger", 15, 60, 2.0, 0.45, 0.25, 0.30,
        ),
        JudgePersona(
            "tt_pace_checker", "TikTok", "Mina (Pace Checker)",
            "Flags dead air, low word energy, or rambling endings",
            "pacing", 15, 50, 2.5, 0.30, 0.50, 0.20,
        ),
    ),
    "Facebook Reels": (
        JudgePersona(
            "fb_relatability", "Facebook Reels", "Rachel (Broad-Audience Viewer)",
            "Judges everyday relatability and universal appeal across age groups",
            "relatability", 15, 60, -1.0, 0.30, 0.30, 0.40,
        ),
        JudgePersona(
            "fb_group_sharer", "Facebook Reels", "David (Group Sharer)",
            "Checks whether people would share this clip into a community group",
            "group_share", 20, 60, 1.0, 0.35, 0.25, 0.40,
        ),
        JudgePersona(
            "fb_story_finisher", "Facebook Reels", "Hannah (Story Finisher)",
            "Requires a clear, satisfying conclusion without abrupt cutoffs",
            "complete_arc", 20, 60, 1.5, 0.30, 0.35, 0.35,
        ),
        JudgePersona(
            "fb_accessibility", "Facebook Reels", "Omar (Caption & Audio Checker)",
            "Checks crisp audio levels, clear subtitles, and zero visual glitches",
            "accessibility", 15, 60, 0.0, 0.20, 0.30, 0.50,
        ),
        JudgePersona(
            "fb_value_reviewer", "Facebook Reels", "Grace (Trust & Value Reviewer)",
            "Passes on clickbait; nominates clear, trustworthy takeaways",
            "trust_value", 20, 60, 2.0, 0.30, 0.25, 0.45,
        ),
    ),
    "X": (
        JudgePersona(
            "x_sharp_take", "X", "Alex (Sharp-Take Critic)",
            "Looks for a crisp contrarian insight or memorable thesis in the first 5s",
            "thesis", 15, 90, 3.0, 0.45, 0.25, 0.30,
        ),
        JudgePersona(
            "x_qt_catalyst", "X", "Sora (Quote-Tweet Catalyst)",
            "Asks 'is there a single quotable line people will quote-post?'",
            "quotability", 15, 75, 2.0, 0.45, 0.20, 0.35,
        ),
        JudgePersona(
            "x_signal_editor", "X", "Ben (Signal-to-Noise Editor)",
            "Cuts fluff ruthlessly; rewards dense, high-signal clips",
            "density", 15, 60, 3.5, 0.30, 0.40, 0.30,
        ),
        JudgePersona(
            "x_builder_peer", "X", "Aisha (Builder & Operator Peer)",
            "Judges domain credibility and practical relevance to practitioners",
            "credibility", 20, 110, 1.0, 0.25, 0.30, 0.45,
        ),
        JudgePersona(
            "x_timeline_scroller", "X", "Leo (Timeline Scroller)",
            "Tests muted autoplay hook and bold caption readability in timeline",
            "autoplay_hook", 15, 60, 0.5, 0.40, 0.30, 0.30,
        ),
    ),
    "Threads": (
        JudgePersona(
            "th_voice_judge", "Threads", "Camila (Conversational Voice)",
            "Rewards warm, human, unscripted-feeling moments over hard sales",
            "warmth", 15, 75, 0.0, 0.35, 0.30, 0.35,
        ),
        JudgePersona(
            "th_reply_starter", "Threads", "Noah (Reply-Chain Starter)",
            "Nominates clips that naturally invite thoughtful community replies",
            "reply_potential", 15, 70, 1.0, 0.40, 0.25, 0.35,
        ),
        JudgePersona(
            "th_community_critic", "Threads", "Tessa (Community Critic)",
            "Checks tone, authenticity, and share-worthiness in casual feeds",
            "authenticity", 15, 80, 1.5, 0.30, 0.30, 0.40,
        ),
        JudgePersona(
            "th_caption_clarity", "Threads", "Rohan (Caption & Visual Checker)",
            "Verifies subtitles and framing read cleanly on mobile",
            "clarity", 15, 75, 0.5, 0.25, 0.25, 0.50,
        ),
        JudgePersona(
            "th_take_evaluator", "Threads", "Ivy (Authentic Take Evaluator)",
            "Looks for memorable perspective with clear beginning and end",
            "perspective", 20, 90, 2.0, 0.35, 0.30, 0.35,
        ),
    ),
}


def list_all_personas() -> dict[str, list[dict]]:
    return {
        platform: [
            {
                "persona_id": p.persona_id,
                "name": p.name,
                "role": p.role,
                "focus": p.focus,
                "ideal_duration_seconds": [p.ideal_min_sec, p.ideal_max_sec],
            }
            for p in personas
        ]
        for platform, personas in PLATFORM_PERSONAS.items()
    }
