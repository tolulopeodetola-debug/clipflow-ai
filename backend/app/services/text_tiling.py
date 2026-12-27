"""ClipsAI-inspired lexical TextTiling topic segmentation and fallback clip finder.

Zero heavy ML dependencies (pure Python stdlib) so it runs reliably in local and
containerized environments while preserving semantic topic boundaries on long
podcasts, interviews, and multi-topic videos.
"""
from __future__ import annotations

from collections import Counter
import math
import re
from statistics import mean, pstdev

_TOKEN_RE = re.compile(r"[a-z0-9']{2,}")
_STOPWORDS = frozenset({
    "the", "and", "that", "this", "with", "for", "from", "have", "has", "had",
    "was", "were", "are", "you", "your", "they", "their", "them", "what", "when",
    "where", "which", "who", "how", "why", "but", "not", "just", "like", "know",
    "about", "into", "out", "over", "then", "than", "there", "here", "all", "can",
    "will", "would", "could", "should", "been", "being", "really", "very", "yeah",
    "okay", "right", "well", "going", "think", "going", "actually", "basically",
    "because", "some", "more", "most", "much", "also", "even", "only", "still",
    "our", "its", "his", "her", "she", "him", "did", "does", "don't", "it's",
    "that's", "we're", "you're", "i'm", "i've", "they're",
})


def _stem(tok: str) -> str:
    if len(tok) <= 4:
        return tok
    for suffix in ("ation", "ition", "ment", "ness", "ings", "ing", "ers", "ies", "ed", "es", "ly", "s"):
        if tok.endswith(suffix) and len(tok) - len(suffix) >= 3:
            return tok[: -len(suffix)]
    return tok


def _tokenize(text: str) -> list[str]:
    return [
        _stem(tok)
        for tok in _TOKEN_RE.findall((text or "").lower())
        if tok not in _STOPWORDS
    ]


def _cosine_similarity(left: Counter[str], right: Counter[str], idf: dict[str, float]) -> float:
    if not left or not right:
        return 0.0
    shared = set(left).intersection(right)
    if not shared:
        return 0.0
    dot = sum(left[t] * right[t] * (idf.get(t, 1.0) ** 2) for t in shared)
    norm_l = math.sqrt(sum((c * idf.get(t, 1.0)) ** 2 for t, c in left.items()))
    norm_r = math.sqrt(sum((c * idf.get(t, 1.0)) ** 2 for t, c in right.items()))
    if norm_l <= 0 or norm_r <= 0:
        return 0.0
    return dot / (norm_l * norm_r)


def _smooth(values: list[float], width: int = 3) -> list[float]:
    if not values or width <= 1:
        return list(values)
    half = width // 2
    out: list[float] = []
    n = len(values)
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        out.append(sum(values[lo:hi]) / (hi - lo))
    return out


def _depth_scores(similarities: list[float]) -> list[float]:
    """Compute Hearst / ClipsAI TextTiling depth scores at each inter-segment gap."""
    n = len(similarities)
    depths = [0.0] * n
    for i in range(n):
        left_peak = similarities[i]
        j = i
        while j > 0 and similarities[j - 1] >= left_peak:
            j -= 1
            left_peak = similarities[j]
        right_peak = similarities[i]
        k = i
        while k + 1 < n and similarities[k + 1] >= right_peak:
            k += 1
            right_peak = similarities[k]
        depths[i] = max(0.0, (left_peak - similarities[i]) + (right_peak - similarities[i]))
    return depths


def find_topic_boundaries(
    segments: list[dict],
    *,
    block_size: int = 3,
    smoothing_width: int = 3,
    cutoff_std_multiplier: float = 0.35,
    pause_boost_seconds: float = 1.6,
) -> list[int]:
    """Return 1-based segment indices where a new topic begins (TextTiling valleys + pauses)."""
    usable = [s for s in segments if str(s.get("text") or "").strip()]
    n = len(usable)
    if n < 4:
        return []

    token_lists = [_tokenize(str(s.get("text") or "")) for s in usable]
    doc_freq: Counter[str] = Counter()
    for toks in token_lists:
        for tok in set(toks):
            doc_freq[tok] += 1
    idf = {tok: math.log((n + 1) / (df + 1)) + 1.0 for tok, df in doc_freq.items()}

    similarities: list[float] = []
    pause_gaps: list[float] = []
    for gap in range(n - 1):
        left_counter: Counter[str] = Counter()
        for idx in range(max(0, gap - block_size + 1), gap + 1):
            left_counter.update(token_lists[idx])
        right_counter: Counter[str] = Counter()
        for idx in range(gap + 1, min(n, gap + 1 + block_size)):
            right_counter.update(token_lists[idx])
        sim = _cosine_similarity(left_counter, right_counter, idf)
        try:
            pause = max(0.0, float(usable[gap + 1]["start"]) - float(usable[gap]["end"]))
        except (KeyError, TypeError, ValueError):
            pause = 0.0
        # Penalize similarity across noticeable speaker pauses to favor natural cut points.
        if pause >= pause_boost_seconds:
            sim *= max(0.25, 1.0 - min(0.65, (pause - pause_boost_seconds) * 0.15))
        similarities.append(sim)
        pause_gaps.append(pause)

    smoothed = _smooth(similarities, width=smoothing_width)
    depths = _depth_scores(smoothed)
    nonzero = [d for d in depths if d > 0]
    pause_boundary_threshold = max(1.8, pause_boost_seconds * 1.25)
    if not nonzero:
        return [i + 1 for i, p in enumerate(pause_gaps) if p >= pause_boundary_threshold]

    threshold = mean(nonzero) + cutoff_std_multiplier * pstdev(nonzero)
    boundaries: list[int] = []
    for i, depth in enumerate(depths):
        is_local_peak = (
            (i == 0 or depth >= depths[i - 1])
            and (i == len(depths) - 1 or depth >= depths[i + 1])
        )
        if (is_local_peak and depth >= threshold and depth > 0.02) or pause_gaps[i] >= pause_boundary_threshold:
            boundaries.append(i + 1)
    return boundaries


def chunk_long_transcript(
    segments: list[dict],
    *,
    max_chars: int = 14_000,
    overlap_segments: int = 2,
) -> list[list[dict]]:
    """Split long transcripts into LLM-friendly chunks along TextTiling topic boundaries."""
    usable = [s for s in segments if str(s.get("text") or "").strip()]
    if not usable:
        return []

    formatted_lens = [
        len(f'[{float(s["start"]):.2f} - {float(s["end"]):.2f}] {s["text"]}') + 1
        for s in usable
    ]
    if sum(formatted_lens) <= max_chars:
        return [usable]

    boundaries = set(find_topic_boundaries(usable))
    chunks: list[list[dict]] = []
    start_idx = 0
    n = len(usable)

    while start_idx < n:
        acc = 0
        end_idx = start_idx
        last_boundary = None
        while end_idx < n and (acc + formatted_lens[end_idx] <= max_chars or end_idx == start_idx):
            acc += formatted_lens[end_idx]
            end_idx += 1
            if end_idx in boundaries and acc >= max_chars * 0.45:
                last_boundary = end_idx
        cut = last_boundary if (end_idx < n and last_boundary is not None) else end_idx
        chunks.append(usable[start_idx:cut])
        if cut >= n:
            break
        start_idx = max(start_idx + 1, cut - overlap_segments)
    return chunks


def _overlap_ratio(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    inter = max(0.0, min(a_end, b_end) - max(a_start, b_start))
    denom = min(a_end - a_start, b_end - b_start)
    return (inter / denom) if denom > 0 else 0.0


def deduplicate_candidates(candidates: list[dict], *, max_overlap: float = 0.55) -> list[dict]:
    """Keep highest-scoring non-redundant candidates across chunked or hybrid passes."""
    ordered = sorted(candidates, key=lambda c: int(c.get("engagement_score", 0)), reverse=True)
    kept: list[dict] = []
    for cand in ordered:
        c_start = float(cand["start"])
        c_end = float(cand["end"])
        if any(_overlap_ratio(c_start, c_end, float(k["start"]), float(k["end"])) >= max_overlap for k in kept):
            continue
        kept.append(cand)
    return kept


def generate_tiling_candidates(
    segments: list[dict],
    video_duration: float,
    *,
    min_seconds: int = 30,
    max_seconds: int = 90,
    heatmap_peaks: list[dict] | None = None,
    chapters: list[dict] | None = None,
    max_candidates: int = 5,
) -> list[dict]:
    """Deterministic ClipsAI-style TextTiling candidate finder (fallback & signal booster)."""
    usable = [s for s in segments if str(s.get("text") or "").strip()]
    if not usable or video_duration <= 0:
        return []

    eff_min = min(min_seconds, 12) if video_duration < min_seconds else min_seconds
    eff_max = min(max_seconds, max(eff_min + 5, video_duration))

    boundaries = [0] + find_topic_boundaries(usable) + [len(usable)]
    # Ensure chapter starts also act as candidate anchors when provided.
    if chapters:
        chapter_starts = [float(ch["start_time"]) for ch in chapters if "start_time" in ch]
        for ch_t in chapter_starts:
            nearest = min(range(len(usable)), key=lambda i: abs(float(usable[i]["start"]) - ch_t))
            if nearest not in boundaries:
                boundaries.append(nearest)
    boundaries = sorted(set(b for b in boundaries if 0 <= b <= len(usable)))

    raw_windows: list[tuple[float, float, list[dict]]] = []
    for i in range(len(boundaries) - 1):
        seg_slice = usable[boundaries[i]:boundaries[i + 1]]
        if not seg_slice:
            continue
        w_start = max(0.0, float(seg_slice[0]["start"]))
        w_end = min(video_duration, float(seg_slice[-1]["end"]))
        dur = w_end - w_start

        # Grow short topic tiles across adjacent tiles until within [eff_min, eff_max].
        j = i + 1
        while dur < eff_min and j < len(boundaries) - 1:
            next_slice = usable[boundaries[j]:boundaries[j + 1]]
            if not next_slice:
                j += 1
                continue
            proposed_end = min(video_duration, float(next_slice[-1]["end"]))
            if proposed_end - w_start > eff_max:
                break
            seg_slice = seg_slice + next_slice
            w_end = proposed_end
            dur = w_end - w_start
            j += 1

        # Trim overly long topic tiles at the last segment fitting within eff_max.
        if dur > eff_max:
            trimmed = []
            for seg in seg_slice:
                if float(seg["end"]) - w_start <= eff_max:
                    trimmed.append(seg)
                else:
                    break
            if trimmed:
                seg_slice = trimmed
                w_end = min(video_duration, float(seg_slice[-1]["end"]))
                dur = w_end - w_start

        if eff_min <= dur <= eff_max:
            raw_windows.append((w_start, w_end, seg_slice))

    # If TextTiling produced no window inside duration bounds, build sliding windows over usable segments.
    if not raw_windows:
        target = min(eff_max, max(eff_min, 45.0))
        idx = 0
        while idx < len(usable):
            w_start = max(0.0, float(usable[idx]["start"]))
            acc: list[dict] = []
            k = idx
            while k < len(usable) and float(usable[k]["end"]) - w_start <= eff_max:
                acc.append(usable[k])
                if float(usable[k]["end"]) - w_start >= target:
                    k += 1
                    break
                k += 1
            if acc:
                w_end = min(video_duration, float(acc[-1]["end"]))
                if eff_min <= (w_end - w_start) <= eff_max:
                    raw_windows.append((w_start, w_end, acc))
            idx = max(idx + 1, k)

    peaks = heatmap_peaks or []
    scored: list[dict] = []
    for w_start, w_end, seg_slice in raw_windows:
        full_text = " ".join(str(s.get("text") or "").strip() for s in seg_slice).strip()
        if not full_text:
            continue
        words = full_text.split()
        dur = w_end - w_start
        wps = len(words) / max(dur, 1.0)
        # Base score rewards clear pacing (2.0–3.5 words/sec) and lexical richness.
        toks = _tokenize(full_text)
        richness = (len(set(toks)) / max(len(toks), 1)) if toks else 0.0
        pacing_bonus = 12 if 1.8 <= wps <= 3.8 else 5
        question_or_hook_bonus = 6 if ("?" in full_text[:180] or "!" in full_text[:180]) else 0
        peak_bonus = 0
        for peak in peaks:
            if float(peak.get("end_time", 0)) >= w_start and float(peak.get("start_time", 0)) <= w_end:
                peak_bonus = max(peak_bonus, int(round(14 * float(peak.get("intensity", 0.7)))))
        score = max(45, min(92, int(round(52 + pacing_bonus + richness * 18 + question_or_hook_bonus + peak_bonus))))

        first_line = str(seg_slice[0].get("text") or "").strip()
        title_words = [w.strip(",.;:!?\"'") for w in first_line.split()[:8] if w.strip(",.;:!?\"'")]
        title = " ".join(title_words)[:72].strip() or "Key Topic Highlight"
        hook = first_line[:160]
        summary = full_text[:240]
        reason_parts = ["Detected as a cohesive topic segment via TextTiling semantic boundaries."]
        if peak_bonus > 0:
            reason_parts.append("Aligned with a YouTube Most-Replayed audience retention peak.")
        scored.append({
            "start": round(w_start, 2),
            "end": round(w_end, 2),
            "title": title,
            "hook": hook,
            "summary": summary,
            "reason": " ".join(reason_parts),
            "engagement_score": score,
        })

    return deduplicate_candidates(scored)[:max_candidates]
