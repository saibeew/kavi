"""
KAVI-specific prompt builders for multi-account, brand-aware content generation.
Keeps prompt logic separate from the AI engine for maintainability.

Existing prompt templates (SYSTEM_PROMPT, MAIN_TASK_PROMPT, etc.) are preserved
below for backward compatibility with the generic pipeline.
"""

# ─── Legacy Prompts (generic pipeline — keep as-is) ──────────

SYSTEM_PROMPT = "You are a geopolitical financial content engine."

MAIN_TASK_PROMPT = """
Convert the input news into these formats:
1. LinkedIn post: professional, analytical, institutional tone.
2. Instagram caption: short, emotional, hook-based, trader mindset.
3. Community post: friendly, discussion-driven.
4. 5-Slide Carousel: Enforce < 15 words per slide.
5. 5 Cinematic Image Prompts.
6. Trending Hashtags: 5-10 contextually relevant, high-traffic hashtags.

OUTPUT FORMAT:
Output a JSON object with this structure:
{{
  "is_community_only": {is_community_only},
  "linkedin_post": "...",
  "instagram_caption": "...",
  "community_post": "...",
  "carousel_slides": ["slide 1", ...],
  "image_prompts": ["prompt 1", ...],
  "trending_hashtags": ["#hashtag1", ...]
}}

INPUT NEWS:
{news_input}
"""

COMMUNITY_ONLY_PROMPT = """
[STRICT MODE: COMMUNITY ONLY]
Only generate 'community_post' and 'trending_hashtags'.
Leave all other fields as empty strings or empty lists.

OUTPUT FORMAT:
Output a JSON object with this structure:
{{
  "is_community_only": true,
  "linkedin_post": "",
  "instagram_caption": "",
  "community_post": "...",
  "carousel_slides": [],
  "image_prompts": [],
  "trending_hashtags": ["#hashtag1", ...]
}}

INPUT NEWS:
{news_input}
"""

REFINEMENT_PROMPT = """
SYSTEM: You are a geopolitical financial content engine.

CONTEXT — ORIGINAL CONTENT:
{original_content}

TASK — USER REVISION REQUEST:
{revision_request}

OUTPUT FORMAT:
Rewrite the content according to the revision instructions.
Stay in the exact same JSON format as the original.
"""

TRANSCRIPTION_PROMPT = (
    "Transcribe this audio file accurately and provide a clear summary "
    "of any geopolitical or financial news mentioned."
)

VISION_ANALYSIS_PROMPT = (
    "Analyze this image and describe the geopolitical or financial event, "
    "data, or news it contains. Provide a comprehensive summary that can "
    "be used to generate social media content."
)

IMAGE_STYLE_SUFFIX = (
    ", cinematic, high-fidelity, financial news aesthetic, "
    "professional photography, 8k"
)


# ─── KAVI Prompt Builders ─────────────────────────────────────

def build_kavi_prompt(
    account_id: str,
    platform: str,
    format_type: str,
    style_examples: list[str] | None = None,
) -> str:
    """
    Build the full system prompt for KAVI content generation.

    Injects:
    - Account identity (name, tone)
    - Account brand rules (NEVER / ALWAYS)
    - Platform-specific guidance
    - Format-specific guidance
    - Style memory examples (if provided)

    Args:
        account_id:     Key in KAVI_ACCOUNTS (e.g. "beewquant")
        platform:       Target platform (e.g. "linkedin")
        format_type:    Content format (e.g. "post", "thread")
        style_examples: List of approved post texts for style injection

    Returns:
        Complete system prompt string.
    """
    from config.settings import Config

    accounts = Config.KAVI_ACCOUNTS
    platform_guidance = Config.PLATFORM_GUIDANCE
    format_guidance = Config.FORMAT_GUIDANCE

    account = accounts.get(account_id, accounts["beewquant"])
    p_guide = platform_guidance.get(platform, "Write clearly and concisely for the target platform.")
    f_guide = format_guidance.get(format_type, "Write a clear, well-structured post.")

    lines = [
        f"You are KAVI — the AI content engine for {account['name']}.",
        "",
        f"ACCOUNT IDENTITY:",
        f"  Name: {account['name']}",
        f"  Tone: {account['tone']}",
        "",
        "BRAND RULES (MUST FOLLOW EXACTLY):",
        account["rules"].strip(),
        "",
        f"PLATFORM: {platform.upper()}",
        f"Platform guidance: {p_guide}",
        "",
        f"FORMAT: {format_type.upper()}",
        f"Format guidance: {f_guide}",
    ]

    # Style memory section
    if style_examples:
        lines += [
            "",
            "STYLE MEMORY — EXAMPLES OF APPROVED POSTS FOR THIS ACCOUNT & PLATFORM:",
            "(Match the voice, structure, and tone of these examples exactly.)",
        ]
        for i, example in enumerate(style_examples, 1):
            lines.append(f"\n--- Example {i} ---")
            lines.append(example.strip())

    if format_type == "carousel":
        lines += [
            "",
            "─" * 60,
            "OUTPUT FORMAT: JSON",
            "You MUST output a JSON object with this structure:",
            "{",
            '  "content_text": "Instagram caption text including hashtags",',
            '  "carousel_slides": ["text for slide 1", "text for slide 2", ...],',
            '  "image_prompts": ["dalle prompt for slide 1", "dalle prompt for slide 2", ...]',
            "}",
            "",
            "SLIDE CONSTRAINTS:",
            "- 5-7 slides total.",
            "- Max 15 words per slide.",
            "- Slide 1 is a hook.",
            "- Last slide is a summary + CTA.",
        ]
    else:
        lines += [
            "",
            "─" * 60,
            "Output ONLY the post content. No preamble, no 'Here is a draft:',"
            " no explanation. Just the content.",
        ]

    return "\n".join(lines)


def build_revision_prompt(original_draft: str, correction_instruction: str) -> str:
    """
    Build a simple revision prompt.

    Args:
        original_draft:         The current draft text.
        correction_instruction: What the user wants changed.

    Returns:
        Prompt string for the AI to revise the draft.
    """
    return (
        f"ORIGINAL DRAFT:\n{original_draft}\n\n"
        f"REVISION INSTRUCTION:\n{correction_instruction}\n\n"
        "Revise the draft accordingly. "
        "Output only the revised content, no explanation."
    )


def build_weekly_report_prompt(stats: dict) -> str:
    """
    Build a prompt for generating a founder briefing.

    Args:
        stats: Dict with keys:
            week_label, total_posts, top_posts, follower_growth,
            correction_rate, best_format, worst_account

    Returns:
        Prompt string for Gemini Pro to generate the weekly report.
    """
    top_posts_text = ""
    for p in stats.get("top_posts", []):
        top_posts_text += (
            f"  • {p.get('account', 'N/A')} | {p.get('platform', 'N/A')} "
            f"| Score: {p.get('score', 'N/A')} | \"{p.get('snippet', '')[:80]}\"\n"
        )
    if not top_posts_text:
        top_posts_text = "  No scored posts yet this week.\n"

    follower_growth = stats.get("follower_growth", {})
    growth_text = (
        "\n".join([f"  • {k}: +{v}" for k, v in follower_growth.items()])
        if follower_growth
        else "  (Follower data requires platform API connections.)"
    )

    style_counts = stats.get("style_memory_counts", {})
    style_text = "\n".join([f"  • {k}: {v} approved posts" for k, v in style_counts.items()])

    prompt = f"""You are KAVI's analytics engine. Write a concise founder briefing for the week of {stats.get('week_label', 'this week')}.

DATA SUMMARY:
  Total posts published: {stats.get('total_posts', 0)}
  Correction rate: {stats.get('correction_rate', 0):.1f}% (percentage of drafts that needed editing)
  Best performing format: {stats.get('best_format', 'N/A')}
  Account needing most attention: {stats.get('worst_account', 'N/A')}

TOP PERFORMING POSTS:
{top_posts_text}
FOLLOWER GROWTH:
{growth_text}

STYLE MEMORY BANK:
{style_text}

INSTRUCTIONS:
Write a founder briefing under 400 words with these clear sections:
1. WEEK AT A GLANCE — key numbers in 2-3 sentences
2. TOP PERFORMERS — what worked and why
3. WHAT TO DO MORE OF — 2-3 actionable recommendations
4. WHAT TO FIX — honest assessment of the worst_account and high correction rate if applicable
5. RECOMMENDED CONTENT FOR NEXT WEEK — 3 specific topic ideas

Write in plain text. No markdown. Professional but direct tone.
"""
    return prompt
