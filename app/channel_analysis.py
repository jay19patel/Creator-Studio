"""Analyze how well a YouTube channel's branding matches its actual synced videos."""

from __future__ import annotations

import json
import logging
import re
import shlex
from collections import Counter
from typing import Any

from app.llm import complete
from app.models import YouTubeChannel, YouTubeVideo

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9+#.-]{2,}")
_STOP_WORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "your", "you", "how",
        "what", "why", "when", "are", "was", "were", "have", "has", "will", "into",
        "about", "more", "best", "new", "video", "videos", "shorts", "short", "part",
        "full", "free", "using", "make", "made", "tutorial", "guide", "2024", "2025",
        "2026", "2027", "hindi", "english", "india", "not", "all", "can", "get",
        "one", "out", "now", "top", "day", "just", "like", "our", "their", "them",
    }
)


def parse_channel_keywords(raw: str) -> list[str]:
    """Parse YouTube brandingSettings.channel.keywords into clean unique terms."""
    cleaned = (raw or "").strip()
    if not cleaned:
        return []
    if "," in cleaned and '"' not in cleaned:
        parts = [p.strip() for p in cleaned.split(",")]
    else:
        try:
            parts = shlex.split(cleaned)
        except ValueError:
            parts = re.split(r"[,;\n]+", cleaned)
    seen: set[str] = set()
    out: list[str] = []
    for part in parts:
        term = part.strip(" ,;")
        key = term.lower()
        if not term or key in seen:
            continue
        seen.add(key)
        out.append(term)
    return out


def format_keywords_for_youtube(keywords: str | list[str]) -> str:
    """Format keywords for YouTube brandingSettings (quote multi-word phrases)."""
    terms = parse_channel_keywords(keywords) if isinstance(keywords, str) else [k.strip() for k in keywords if k.strip()]
    formatted = [f'"{t}"' if " " in t else t for t in terms]
    return " ".join(formatted)[:500]


def _extract_video_terms(videos: list[YouTubeVideo], top_n: int = 12) -> list[tuple[str, int]]:
    weights: Counter[str] = Counter()
    for v in videos:
        boost = 2 if v.view_count > 1000 else 1
        for word in _WORD_RE.findall((v.title or "").lower()):
            if word in _STOP_WORDS or word.isdigit():
                continue
            weights[word] += boost
        if v.content_tag and v.content_tag != "untagged":
            weights[v.content_tag.lower()] += 2
    return weights.most_common(top_n)


def derive_default_focus_topics(channel: YouTubeChannel, max_topics: int = 14) -> list[str]:
    """Auto-extract niche focus topics from a channel's keywords, description, and top videos."""
    terms: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        clean = raw.strip(" ,.;:#|•\t\n").lower()
        if len(clean) < 2 or clean in _STOP_WORDS or clean.isdigit() or clean in seen:
            return
        seen.add(clean)
        terms.append(clean)

    # 1. Explicit YouTube channel keywords first (highest signal)
    for kw in parse_channel_keywords(channel.keywords):
        _add(kw)
        if len(terms) >= max_topics:
            return terms

    # 2. High-weight terms from synced video titles & tags
    videos = sorted(list(channel.videos or []), key=lambda v: v.view_count, reverse=True)
    for word, _weight in _extract_video_terms(videos, top_n=16):
        _add(word)
        if len(terms) >= max_topics:
            return terms

    # 3. Meaningful keywords from channel description
    for word in _WORD_RE.findall((channel.description or "").lower()):
        _add(word)
        if len(terms) >= max_topics:
            return terms

    return terms


def get_channel_focus_topics(channel: YouTubeChannel, max_topics: int = 16) -> list[str]:
    """Return user-customized focus topics if set, otherwise auto-derived YouTube niche topics."""
    manual = parse_channel_keywords(channel.focus_topics or "")
    if manual:
        return [t.lower() for t in manual][:max_topics]
    return derive_default_focus_topics(channel, max_topics=max_topics)


def get_combined_focus_topics(channels: list[YouTubeChannel], max_topics: int = 18) -> list[str]:
    """Merge unique focus topics across all linked channels."""
    merged: list[str] = []
    seen: set[str] = set()
    for ch in channels:
        for topic in get_channel_focus_topics(ch):
            if topic not in seen:
                seen.add(topic)
                merged.append(topic)
            if len(merged) >= max_topics:
                return merged
    return merged


def topic_match_score(text: str, topics: list[str]) -> int:
    """Count how many focus topics (or their key words) appear in the given text."""
    if not topics:
        return 0
    haystack = (text or "").lower()
    if not haystack:
        return 0
    score = 0
    for topic in topics:
        t = topic.lower().strip()
        if not t:
            continue
        if t in haystack:
            score += 2
            continue
        # For multi-word topics like "algo trading python", allow strong sub-word hits.
        parts = [p for p in re.split(r"\s+", t) if len(p) >= 3 and p not in _STOP_WORDS]
        if any(re.search(rf"\b{re.escape(p)}\b", haystack) for p in parts):
            score += 1
    return score


def parse_sections_json(raw: str) -> list[dict[str, Any]]:
    """Safely deserialize stored channel sections JSON."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except ValueError:
        return []


def analyze_channel_profile(channel: YouTubeChannel) -> dict[str, Any]:
    """Build a local SEO and content-alignment report from channel metadata and videos."""
    description = (channel.description or "").strip()
    keywords = parse_channel_keywords(channel.keywords)
    sections = parse_sections_json(channel.sections_json)
    videos = list(channel.videos or [])
    desc_lower = description.lower()
    is_synced = channel.profile_synced_at is not None

    title_corpus = " ".join((v.title or "").lower() for v in videos)
    tag_counts: Counter[str] = Counter(
        (v.content_tag or "untagged") for v in videos
    )

    covered_keywords: list[str] = []
    missing_from_videos: list[str] = []
    for kw in keywords:
        kw_lower = kw.lower()
        if kw_lower in title_corpus or (tag_counts.get(kw_lower, 0) > 0):
            covered_keywords.append(kw)
        else:
            missing_from_videos.append(kw)

    existing_kw_lower = {k.lower() for k in keywords}
    suggested_keywords: list[str] = []
    for term, _weight in _extract_video_terms(videos, top_n=20):
        if term not in existing_kw_lower:
            suggested_keywords.append(term)
        if len(suggested_keywords) >= 10:
            break

    has_cta = any(tok in desc_lower for tok in ("subscribe", "follow", "join", "contact", "email", "business", "http"))
    has_schedule = any(tok in desc_lower for tok in ("every ", "weekly", "daily", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "new video"))

    checks: list[dict[str, str]] = []
    score = 0

    if 150 <= len(description) <= 1000:
        score += 30
        checks.append({"section": "description", "label": "Description length", "status": "ok", "detail": f"{len(description)} / 1000 chars — ideal SEO length."})
    elif len(description) > 0:
        score += 15
        checks.append({"section": "description", "label": "Description length", "status": "warn", "detail": f"{len(description)} chars — aim for 150–1000 chars with your niche and value."})
    elif not is_synced:
        checks.append({"section": "description", "label": "Description length", "status": "tip", "detail": "Not synced yet — click Sync from YouTube to pull your live description."})
    else:
        checks.append({"section": "description", "label": "Description length", "status": "bad", "detail": "Channel description is empty."})

    if len(keywords) >= 5:
        score += 25
        checks.append({"section": "keywords", "label": "Channel keywords", "status": "ok", "detail": f"{len(keywords)} keywords configured."})
    elif keywords:
        score += 12
        checks.append({"section": "keywords", "label": "Channel keywords", "status": "warn", "detail": f"Only {len(keywords)} keyword(s). Aim for 5–15 niche terms."})
    elif not is_synced:
        checks.append({"section": "keywords", "label": "Channel keywords", "status": "tip", "detail": "Not synced yet — click Sync from YouTube to pull your keywords."})
    else:
        checks.append({"section": "keywords", "label": "Channel keywords", "status": "bad", "detail": "No channel keywords set yet."})

    if has_cta:
        score += 15
        checks.append({"section": "cta", "label": "CTA / Contact info", "status": "ok", "detail": "Includes subscribe, link, or contact cue."})
    elif is_synced:
        checks.append({"section": "cta", "label": "CTA / Contact info", "status": "warn", "detail": "Add a subscribe CTA, social link, or business email."})
    else:
        checks.append({"section": "cta", "label": "CTA / Contact info", "status": "tip", "detail": "Will analyze after syncing your YouTube profile."})

    if has_schedule:
        score += 10
        checks.append({"section": "schedule", "label": "Upload schedule", "status": "ok", "detail": "Mentions posting cadence."})
    else:
        checks.append({"section": "schedule", "label": "Upload schedule", "status": "tip", "detail": "Optional: tell viewers how often you upload."})

    if channel.banner_url:
        score += 15
        checks.append({"section": "banner", "label": "Channel banner", "status": "ok", "detail": "Banner artwork is live on YouTube."})
    elif not is_synced:
        checks.append({"section": "banner", "label": "Channel banner", "status": "tip", "detail": "Not synced yet — click Sync from YouTube to check your banner."})
    else:
        checks.append({"section": "banner", "label": "Channel banner", "status": "warn", "detail": "No banner detected. Upload a 2048×1152 image or use Regenerate brand."})

    if videos and keywords:
        overlap_ratio = len(covered_keywords) / len(keywords)
        if overlap_ratio >= 0.4:
            score += 5
            checks.append({"section": "alignment", "label": "Keyword ↔ video alignment", "status": "ok", "detail": f"{len(covered_keywords)}/{len(keywords)} keywords match your synced videos."})
        else:
            checks.append({"section": "alignment", "label": "Keyword ↔ video alignment", "status": "warn", "detail": f"Only {len(covered_keywords)}/{len(keywords)} keywords appear in video titles/tags."})
    elif videos:
        checks.append({"section": "alignment", "label": "Keyword ↔ video alignment", "status": "tip", "detail": "Add keywords aligned with your synced video titles and tags."})

    top_tags = [{"tag": tag, "count": count} for tag, count in tag_counts.most_common(6)]
    return {
        "score": min(100, score),
        "description_length": len(description),
        "keywords_list": keywords,
        "covered_keywords": covered_keywords,
        "missing_from_videos": missing_from_videos,
        "suggested_keywords": suggested_keywords,
        "top_tags": top_tags,
        "checks": checks,
    }


def generate_ai_channel_suggestions(channel: YouTubeChannel) -> dict[str, Any]:
    """Use the configured LLM to draft an improved channel description and keywords."""
    videos = sorted(list(channel.videos or []), key=lambda v: v.view_count, reverse=True)[:10]
    video_lines = "\n".join(f"- {v.title} ({v.view_count} views, tag: {v.content_tag or 'untagged'})" for v in videos)
    prompt = (
        "You are a YouTube SEO strategist. Return ONLY valid JSON with keys "
        '"description" (string, 250-700 chars, clear value prop + CTA) and '
        '"keywords" (array of 8-12 concise search keywords).\n\n'
        f"Channel title: {channel.channel_title}\n"
        f"Current description: {(channel.description or '')[:500]}\n"
        f"Current keywords: {channel.keywords or ''}\n"
        f"Top synced videos:\n{video_lines or '- (no videos synced yet)'}"
    )
    raw = complete(prompt, max_tokens=450, timeout=45)
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        raise ValueError("AI model did not return valid JSON suggestions.")
    data = json.loads(match.group(0))
    desc = str(data.get("description") or "").strip()[:1000]
    kw_list = data.get("keywords") or []
    if not isinstance(kw_list, list):
        kw_list = parse_channel_keywords(str(kw_list))
    cleaned_kw = [str(k).strip() for k in kw_list if str(k).strip()][:15]
    return {"description": desc, "keywords": ", ".join(cleaned_kw), "keywords_list": cleaned_kw}


def generate_full_brand_kit(
    channel: YouTubeChannel,
    *,
    niche: str = "",
    audience: str = "",
    tagline: str = "",
    style: str = "tech_blue",
) -> dict[str, Any]:
    """Generate a cohesive channel title, tagline, SEO description, and keywords.

    Uses the configured AI model when available, with a reliable deterministic
    fallback built from the channel's real metadata and synced videos.
    """
    videos = sorted(list(channel.videos or []), key=lambda v: v.view_count, reverse=True)[:12]
    video_terms = [term for term, _ in _extract_video_terms(videos, top_n=12)]
    existing_kw = parse_channel_keywords(channel.keywords)
    channel_name = (channel.channel_title or "Your Channel").strip()
    handle = (channel.handle or "").strip()

    inferred_niche = (niche or "").strip()
    if not inferred_niche:
        if video_terms:
            inferred_niche = " · ".join(t.title() for t in video_terms[:3])
        elif existing_kw:
            inferred_niche = " · ".join(k.title() for k in existing_kw[:3])
        else:
            inferred_niche = "Tech, Coding & Creator Tips"

    inferred_audience = (audience or "").strip() or "developers, learners, and curious creators"
    inferred_tagline = (tagline or "").strip() or inferred_niche[:56]

    # Try AI model first when configured; gracefully fall back if offline/unset.
    from app.config import get_settings

    if get_settings().llm_model:
        try:
            video_lines = "\n".join(
                f"- {v.title} ({v.view_count} views, tag: {v.content_tag or 'untagged'})" for v in videos[:10]
            )
            prompt = (
                "You are a senior YouTube brand & SEO strategist. Return ONLY valid JSON with keys:\n"
                '- "title": keep or refine the channel name (max 45 chars)\n'
                '- "tagline": punchy banner subtitle, max 50 chars (e.g. "Tutorials • AI Tools • Coding Shorts")\n'
                '- "description": engaging SEO channel description, 350-750 chars, clear value prop + upload cadence + subscribe CTA\n'
                '- "keywords": array of 10-12 focused search keywords\n\n'
                f"Channel name: {channel_name}\n"
                f"Handle: {handle}\n"
                f"Niche/focus: {inferred_niche}\n"
                f"Target audience: {inferred_audience}\n"
                f"Current description: {(channel.description or '')[:500]}\n"
                f"Banner style: {style}\n"
                f"Top videos:\n{video_lines or '- (no videos synced yet)'}"
            )
            raw = complete(prompt, max_tokens=550, timeout=45)
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            if match:
                data = json.loads(match.group(0))
                ai_desc = str(data.get("description") or "").strip()[:1000]
                ai_kw = data.get("keywords") or []
                if not isinstance(ai_kw, list):
                    ai_kw = parse_channel_keywords(str(ai_kw))
                cleaned_kw = [str(k).strip() for k in ai_kw if str(k).strip()][:15]
                if ai_desc and cleaned_kw:
                    return {
                        "source": "ai",
                        "title": str(data.get("title") or channel_name).strip()[:60],
                        "tagline": str(data.get("tagline") or inferred_tagline).strip()[:64],
                        "description": ai_desc,
                        "keywords": ", ".join(cleaned_kw),
                        "keywords_list": cleaned_kw,
                        "style": style,
                    }
        except Exception:
            logger.warning("brand_kit_ai_fallback", exc_info=True)

    merged_kw: list[str] = []
    seen: set[str] = set()
    seed_terms = [
        *[p.strip() for p in re.split(r"[,·•|/]+", inferred_niche) if p.strip()],
        *existing_kw,
        *video_terms,
        channel_name,
        "tutorials",
        "shorts",
    ]
    for term in seed_terms:
        key = term.lower()
        if len(term) < 2 or key in seen:
            continue
        seen.add(key)
        merged_kw.append(term)
        if len(merged_kw) >= 12:
            break

    top_topics = ", ".join(merged_kw[:4])
    handle_line = f" ({handle})" if handle else ""
    description = (
        f"Welcome to {channel_name}{handle_line}!\n\n"
        f"We create practical videos and bite-sized Shorts covering {top_topics} — built specifically for {inferred_audience}.\n\n"
        "What you'll get here:\n"
        "• Clear, step-by-step tutorials you can actually apply\n"
        "• Honest tool breakdowns, workflows, and developer tips\n"
        "• Fast Shorts to keep you ahead every week\n\n"
        "Subscribe and turn on the bell so you never miss a new upload!"
    )[:1000]

    return {
        "source": "smart_template",
        "title": channel_name,
        "tagline": inferred_tagline[:64],
        "description": description,
        "keywords": ", ".join(merged_kw),
        "keywords_list": merged_kw,
        "style": style,
    }


SUPPORTED_SECTIONS: tuple[str, ...] = (
    "description",
    "keywords",
    "cta",
    "schedule",
    "banner",
    "sections",
    "alignment",
)

_SECTION_LABELS: dict[str, str] = {
    "description": "Channel Description",
    "keywords": "Channel Keywords",
    "cta": "CTA / Contact Info",
    "schedule": "Upload Schedule",
    "banner": "Channel Banner",
    "sections": "Homepage Sections Plan",
    "alignment": "Keyword ↔ Video Alignment",
}


def _pick_theme_from_feedback(feedback: str, fallback: str = "tech_blue") -> str:
    fb = (feedback or "").lower()
    if any(w in fb for w in ("red", "bold", "youtube", "fire", "aggressive")):
        return "creator_red"
    if any(w in fb for w in ("green", "emerald", "teal", "fresh", "nature")):
        return "emerald_dev"
    if any(w in fb for w in ("orange", "warm", "sunset", "pink", "magenta", "vibrant")):
        return "sunset_bold"
    if any(w in fb for w in ("purple", "neon", "violet", "dark", "cyber", "night")):
        return "midnight_neon"
    if any(w in fb for w in ("blue", "cyan", "tech", "clean", "minimal")):
        return "tech_blue"
    return fallback


def _extract_feedback_terms(feedback: str) -> list[str]:
    return [w for w in _WORD_RE.findall((feedback or "").lower()) if w not in _STOP_WORDS][:6]


def _build_section_ai_result(
    channel: YouTubeChannel,
    section: str,
    current_value: str,
    feedback: str,
    videos: list[YouTubeVideo],
) -> dict[str, Any] | None:
    from app.config import get_settings

    if not get_settings().llm_model:
        return None
    video_lines = "\n".join(
        f"- {v.title} ({v.view_count} views, tag: {v.content_tag or 'untagged'})" for v in videos[:10]
    )
    prompt = (
        f"You are a senior YouTube SEO & branding expert. Regenerate ONLY the '{section}' section "
        f"for this YouTube channel.\n"
        f"Channel: {channel.channel_title} ({channel.handle or 'no handle'})\n"
        f"Current value:\n{current_value[:900] or '(empty)'}\n\n"
        f"User feedback to apply carefully:\n{feedback or 'Make it stronger, clearer, and SEO-ready.'}\n\n"
        f"Top synced videos:\n{video_lines or '- (none)'}\n\n"
        "Return ONLY valid JSON with keys:\n"
        '- "value": string (for description/cta/schedule: full updated channel description <= 950 chars; '
        'for keywords/alignment: comma-separated 10-14 keywords; '
        'for banner: punchy banner tagline <= 56 chars; '
        'for sections: recommended shelf list, one per line)\n'
        '- "recommended_theme": one of ["tech_blue","midnight_neon","creator_red","emerald_dev","sunset_bold"] (only meaningful for banner)\n'
        '- "note": one short sentence explaining what changed.'
    )
    try:
        raw = complete(prompt, max_tokens=500, timeout=45)
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if not match:
            return None
        data = json.loads(match.group(0))
        value = str(data.get("value") or "").strip()[:1000]
        if not value:
            return None
        theme = str(data.get("recommended_theme") or "tech_blue")
        if theme not in ("tech_blue", "midnight_neon", "creator_red", "emerald_dev", "sunset_bold"):
            theme = _pick_theme_from_feedback(feedback)
        return {
            "source": "ai",
            "value": value,
            "recommended_theme": theme,
            "note": str(data.get("note") or "Regenerated using AI based on your channel and feedback.").strip(),
        }
    except Exception:
        logger.warning("section_ai_regenerate_failed", extra={"section": section}, exc_info=True)
        return None


def _build_section_fallback(
    channel: YouTubeChannel,
    section: str,
    current_value: str,
    feedback: str,
    videos: list[YouTubeVideo],
) -> dict[str, Any]:
    fb = (feedback or "").strip()
    fb_lower = fb.lower()
    name = (channel.channel_title or "Your Channel").strip()
    handle = (channel.handle or "").strip()
    base_desc = (current_value if section in ("description", "cta", "schedule") else channel.description) or ""
    base_desc = base_desc.strip()
    video_terms = [t for t, _ in _extract_video_terms(videos, top_n=12)]
    fb_terms = _extract_feedback_terms(fb)
    topics = ", ".join((fb_terms[:2] + video_terms[:3])[:4]) or "tutorials, tech & shorts"

    if section == "description":
        is_short = any(w in fb_lower for w in ("short", "concise", "brief", "crisp"))
        is_hinglish = any(w in fb_lower for w in ("hinglish", "hindi"))
        if is_hinglish:
            value = (
                f"{name} me swagat hai{f' ({handle})' if handle else ''}!\n\n"
                f"Yaha milte hain practical {topics} tutorials, developer tips aur quick Shorts — easy aur seedhe style me.\n\n"
                "Naye videos ke liye Subscribe karein aur bell icon dabaye!"
            )
        elif is_short:
            value = (
                f"Welcome to {name}! Practical {topics} tutorials, tips, and fast Shorts for builders and learners. "
                "Subscribe for fresh uploads every week!"
            )
        else:
            focus_note = f"\nFocus: {fb}\n" if fb else "\n"
            value = (
                f"Welcome to {name}{f' ({handle})' if handle else ''}!\n\n"
                f"We create practical videos and bite-sized Shorts about {topics}.{focus_note}"
                "What you'll learn:\n"
                "• Step-by-step tutorials you can use right away\n"
                "• Real-world workflows, tools, and coding insights\n"
                "• Fast Shorts to keep you updated\n\n"
                "Subscribe and hit the bell for weekly uploads!"
            )
        return {"source": "smart_template", "value": value[:1000], "recommended_theme": "tech_blue", "note": "Drafted from your channel info, top videos, and feedback."}

    if section == "cta":
        cta_line = "Subscribe & turn on notifications for weekly uploads!"
        if "instagram" in fb_lower:
            cta_line = "Subscribe for more tutorials & follow us on Instagram for daily updates!"
        elif "email" in fb_lower or "business" in fb_lower or "contact" in fb_lower:
            cta_line = "Subscribe for weekly videos! Business & collaborations: add-your-email@example.com"
        elif "discord" in fb_lower or "community" in fb_lower or "telegram" in fb_lower:
            cta_line = "Subscribe & join our community link in the channel links to learn together!"
        elif fb:
            cta_line = f"{cta_line} {fb}".strip()[:220]
        value = f"{base_desc}\n\n{cta_line}".strip() if base_desc else f"Welcome to {name} — practical {topics}.\n\n{cta_line}"
        return {"source": "smart_template", "value": value[:1000], "recommended_theme": "tech_blue", "note": "Added a clear subscribe/contact CTA while keeping your existing description."}

    if section == "schedule":
        cadence = "New long videos every Sunday & Shorts every Tuesday and Friday!"
        if "daily" in fb_lower:
            cadence = "New Shorts & tips uploaded daily!"
        elif "twice" in fb_lower:
            cadence = "New videos twice a week — every Wednesday and Sunday!"
        elif "weekly" in fb_lower:
            cadence = "Fresh videos every week — subscribe so you never miss one!"
        elif fb:
            cadence = f"Upload Schedule: {fb}".strip()[:180]
        value = f"{base_desc}\n\nUpload Schedule: {cadence}".strip() if base_desc else f"Welcome to {name} — {topics}.\n\nUpload Schedule: {cadence}"
        return {"source": "smart_template", "value": value[:1000], "recommended_theme": "tech_blue", "note": "Added a clear posting schedule to set viewer expectations."}

    if section in ("keywords", "alignment"):
        existing = parse_channel_keywords(current_value or channel.keywords)
        seed = (
            [*fb_terms, *video_terms, name, "tutorials", "shorts"]
            if section == "alignment"
            else [*fb_terms, *existing, *video_terms, name, "tutorials", "shorts"]
        )
        merged: list[str] = []
        seen: set[str] = set()
        for term in seed:
            clean = term.strip(" ,;")
            key = clean.lower()
            if len(clean) < 2 or key in seen:
                continue
            seen.add(key)
            merged.append(clean)
            if len(merged) >= 14:
                break
        note = (
            "Prioritized high-performing terms directly from your synced video titles & tags."
            if section == "alignment"
            else "Combined your feedback, existing keywords, and top video topics."
        )
        return {"source": "smart_template", "value": ", ".join(merged), "recommended_theme": "tech_blue", "note": note}

    if section == "banner":
        theme = _pick_theme_from_feedback(fb, fallback="tech_blue")
        tagline_terms = [t.title() for t in (fb_terms[:3] if fb_terms and len(fb) <= 45 else video_terms[:3])]
        if fb and len(fb) <= 48 and not any(w in fb_lower for w in ("red", "blue", "green", "dark", "neon", "orange", "theme", "color", "colour")):
            tagline = fb.strip()
        elif tagline_terms:
            tagline = " • ".join(tagline_terms)
        else:
            tagline = "Tutorials • AI Tools • Coding Shorts"
        return {
            "source": "smart_template",
            "value": tagline[:64],
            "recommended_theme": theme,
            "note": f"Generated a safe-zone tagline and selected the '{theme.replace('_', ' ').title()}' theme.",
        }

    # sections (homepage shelves recommendation)
    shorts_count = sum(1 for v in videos if 0 < v.duration_seconds <= 60)
    long_count = sum(1 for v in videos if v.duration_seconds > 60)
    top_tags = [t for t, _ in Counter(v.content_tag for v in videos if v.content_tag and v.content_tag != "untagged").most_common(3)]
    plan_lines = [
        "1. Popular Uploads (shows your best videos to new visitors first)",
        f"2. Shorts shelf ({shorts_count} synced Shorts)" if shorts_count else "2. Shorts shelf (add once you publish Shorts)",
        f"3. Long-form Uploads ({long_count} synced videos)" if long_count else "3. Recent Uploads",
    ]
    for idx, tag in enumerate(top_tags, start=4):
        plan_lines.append(f"{idx}. Playlist: {tag.title()} Series")
    if fb:
        plan_lines.append(f"• Custom note applied: {fb}")
    return {
        "source": "smart_template",
        "value": "\n".join(plan_lines),
        "recommended_theme": "tech_blue",
        "note": "Recommended shelf layout based on your synced Shorts, long videos, and top tags. Apply shelves in YouTube Studio → Customization → Home tab.",
    }


def regenerate_channel_section(
    channel: YouTubeChannel,
    section: str,
    current_value: str = "",
    feedback: str = "",
) -> dict[str, Any]:
    """Regenerate a single Content Alignment Analysis section with optional user feedback."""
    key = (section or "").strip().lower()
    if key not in SUPPORTED_SECTIONS:
        raise ValueError(f"Unsupported section '{section}'.")

    videos = sorted(list(channel.videos or []), key=lambda v: v.view_count, reverse=True)
    if key == "description":
        fallback_current = current_value or channel.description or ""
    elif key in ("cta", "schedule"):
        fallback_current = current_value or channel.description or ""
    elif key in ("keywords", "alignment"):
        fallback_current = current_value or ", ".join(parse_channel_keywords(channel.keywords))
    elif key == "banner":
        fallback_current = current_value or channel.banner_tagline or ""
    else:
        secs = parse_sections_json(channel.sections_json)
        fallback_current = current_value or "\n".join(
            f"{s.get('position', i) + 1}. {s.get('title') or s.get('type') or 'Section'}"
            for i, s in enumerate(secs)
        )

    ai_out = _build_section_ai_result(channel, key, fallback_current, feedback, videos)
    generated = ai_out if ai_out is not None else _build_section_fallback(channel, key, fallback_current, feedback, videos)
    return {
        "section": key,
        "label": _SECTION_LABELS[key],
        "current_value": fallback_current,
        "generated_value": generated["value"],
        "recommended_theme": generated["recommended_theme"],
        "note": generated["note"],
        "source": generated["source"],
    }
