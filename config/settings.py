"""
Centralized configuration with validation.
All settings loaded from .env file via python-dotenv.

KAVI Extended: adds KAVI_ACCOUNTS, PLATFORM_GUIDANCE, FORMAT_GUIDANCE, X credentials.
"""

import os
import sys
import logging
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


class Config:
    """Application configuration — loaded once at startup."""

    # ─── AI / LLM ────────────────────────────────────────────
    GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
    GEMINI_PRO_MODEL = os.getenv("GEMINI_PRO_MODEL", "gemini-2.5-pro")

    @classmethod
    def get_gemini_model(cls) -> str:
        """Always returns a valid, working model — never a deprecated one."""
        # Models known to be problematic or deprecated in certain regions
        DEAD_MODELS = [
            "gemini-1.5-flash",
            "gemini-1.5-pro", 
            "gemini-1.0-pro",
            "gemini-pro",
        ]
        model = cls.GEMINI_MODEL
        if model in DEAD_MODELS:
            import logging
            logging.getLogger(__name__).warning(
                f"⚠️ {model} is deprecated. Auto-switching to gemini-2.0-flash"
            )
            return "gemini-2.0-flash"
        return model

    @classmethod
    def get_gemini_pro_model(cls) -> str:
        """Fallback for the Pro model."""
        DEAD_MODELS = ["gemini-1.5-pro", "gemini-1.0-pro"]
        model = cls.GEMINI_PRO_MODEL
        if model in DEAD_MODELS:
            return "gemini-2.5-pro"
        return model

    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
    OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "gpt-4o-mini")

    # ─── Telegram ────────────────────────────────────────────
    TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
    TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
    PUBLISHER_BOT_TOKEN = os.getenv("PUBLISHER_BOT_TOKEN")
    WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")

    # ─── Social Media ────────────────────────────────────────
    DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
    LINKEDIN_ACCESS_TOKEN = os.getenv("LINKEDIN_ACCESS_TOKEN")
    LINKEDIN_PERSON_ID = os.getenv("LINKEDIN_PERSON_ID")
    INSTAGRAM_BUSINESS_ACCOUNT_ID = os.getenv("INSTAGRAM_BUSINESS_ACCOUNT_ID")
    INSTAGRAM_ACCESS_TOKEN = os.getenv("INSTAGRAM_ACCESS_TOKEN")

    # ─── X (Twitter) ─────────────────────────────────────────
    X_API_KEY = os.getenv("X_API_KEY", "")
    X_API_SECRET = os.getenv("X_API_SECRET", "")
    X_ACCESS_TOKEN = os.getenv("X_ACCESS_TOKEN", "")
    X_ACCESS_TOKEN_SECRET = os.getenv("X_ACCESS_TOKEN_SECRET", "")

    # ─── Security ────────────────────────────────────────────
    ALLOWED_USERS: list[int] = []
    RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "10"))

    # ─── Database ────────────────────────────────────────────
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///data/bot.db")

    # ─── Logging ─────────────────────────────────────────────
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

    # ─── Performance ─────────────────────────────────────────
    MAX_WORKERS = int(os.getenv("MAX_WORKERS", "4"))
    CACHE_TTL_HOURS = int(os.getenv("CACHE_TTL_HOURS", "24"))

    # ─── KAVI — Account Definitions ──────────────────────────
    KAVI_ACCOUNTS = {
        "beewquant": {
            "name": "@beewquant",
            "label": "BQ",
            "tone": "institutional, credible, educational. Clean and precise language.",
            "rules": """
NEVER:
- Trade signals or specific entry/exit points
- Guaranteed returns or performance promises
- Financial advice of any kind
- Internal system names: KAVACH, VAJRA, VIDYA, KAVI, DRISHTI
- Hype language: 'guaranteed', 'risk-free', 'to the moon', '100x'
- Account balances or P&L without disclaimers
- Broker promotion

ALWAYS:
- Educational, research-focused tone
- Add disclaimer on any performance content:
  'Past results do not guarantee future performance.'
- Institutional credibility — cite methodology not emotion
- End with a thought-provoking question or insight
""",
            "platforms": ["linkedin", "x", "instagram"],
            "mention_beewquant": True,
        },
        "marketnews": {
            "name": "Market News",
            "label": "MN",
            "tone": "fast, factual, data-driven. No opinions — only data.",
            "rules": """
NEVER:
- Opinions or speculation without data backing
- Mention Beew Quant by name
- Link to @beewquant
- Predict price movements as certainties
- Financial advice

ALWAYS:
- Attribute data sources
- Include timestamps or time context ('as of market open...')
- Factual, neutral language
""",
            "platforms": ["x", "telegram", "instagram"],
            "mention_beewquant": False,
        },
        "memes": {
            "name": "Trading Memes",
            "label": "TM",
            "tone": "funny, viral, casual. Relatable trader humour.",
            "rules": """
NEVER:
- Offensive, targeted, or discriminatory content
- Guaranteed returns or financial advice
- Mention Beew Quant by name
- Link to @beewquant
- Politics or religion

ALWAYS:
- Keep it relatable to retail traders
- Shareable, light, and funny
- Use trader-specific situations (FOMO, red days, sideways markets)
""",
            "platforms": ["instagram", "x", "youtube"],
            "mention_beewquant": False,
        },
        "quantedu": {
            "name": "Quant Education",
            "label": "QE",
            "tone": "technical but accessible, tutorial-style. Explain concepts clearly.",
            "rules": """
NEVER:
- Inaccurate technical claims
- Mention Beew Quant by name
- Link to @beewquant
- Financial advice

ALWAYS:
- Technically accurate content
- Cite sources or methodologies
- Break down complex concepts step by step
- Include practical examples or Python pseudocode where relevant
""",
            "platforms": ["youtube", "x", "linkedin"],
            "mention_beewquant": False,
        },
        "personalfin": {
            "name": "Personal Finance",
            "label": "PF",
            "tone": "simple, friendly, jargon-free. Like advice from a smart friend.",
            "rules": """
NEVER:
- Specific investment advice (which stock/fund to buy)
- Mention Beew Quant by name
- Link to @beewquant
- Complex financial jargon without explanation

ALWAYS:
- General financial education
- Actionable everyday habits
- Compound effect examples
- Encouraging, positive tone
""",
            "platforms": ["instagram", "youtube", "x"],
            "mention_beewquant": False,
        },
        "indianmkts": {
            "name": "Indian Markets",
            "label": "IM",
            "tone": "Hindi-English mix, relatable, local context. References NIFTY, RBI, SEBI.",
            "rules": """
NEVER:
- Tip or signal language (SEBI violation)
- Mention Beew Quant by name
- Link to @beewquant
- Specific buy/sell recommendations

ALWAYS:
- SEBI compliant language
- Local context: NIFTY, Sensex, RBI policy, Union Budget
- Hindi-English code-switch where natural
- Reference Indian market timings and sessions
""",
            "platforms": ["x", "telegram", "instagram"],
            "mention_beewquant": False,
        },
    }

    # ─── KAVI — Platform Guidance ─────────────────────────────
    PLATFORM_GUIDANCE = {
        "linkedin": (
            "Professional, structured, 150-250 words. "
            "Strong hook in the first line (no 'I am excited to share...'). "
            "Use line breaks for readability. "
            "End with a thought-provoking question or insight. "
            "No hashtags in body — add 3 max at the end."
        ),
        "x": (
            "For a single post: punchy, under 280 characters, hook in first 8 words. "
            "For a thread: number each tweet (1/ 2/ 3/), first tweet is the hook. "
            "No filler words."
        ),
        "instagram": (
            "Visual-first, 80-120 words. "
            "Strong hook in first line (users see only 2 lines before 'more'). "
            "Use 3-5 relevant emojis sparingly. "
            "End with a call to thought or question. "
            "Add 5-8 hashtags on a new line."
        ),
        "telegram": (
            "Conversational, 100-200 words. "
            "Feels like a message from a knowledgeable friend. "
            "Can use bullet points. No formal language."
        ),
        "youtube": (
            "Script format. Use [HOOK] [CONTENT] [CTA] markers. "
            "Hook must grab attention within first 5 seconds. "
            "30-90 seconds total read time."
        ),
        "discord": (
            "Community-focused, conversational, 80-150 words. "
            "Invite discussion. End with a question for the community."
        ),
    }

    # ─── KAVI — Format Guidance ───────────────────────────────
    FORMAT_GUIDANCE = {
        "post": "A single standalone post. Hook → insight → call to thought.",
        "thread": (
            "A numbered thread where each entry hooks to the next. "
            "First entry is the hook. Last entry is the summary/CTA."
        ),
        "carousel": (
            "5-7 slides. Slide 1: bold hook. "
            "Slides 2-6: one insight per slide, short and punchy. "
            "Last slide: summary + follow CTA. "
            "Write as: SLIDE 1: ... SLIDE 2: ... etc."
        ),
        "reel_script": (
            "30-60 second spoken script. "
            "Write for voice — short sentences, conversational. "
            "Format: [HOOK - 5s] [POINT 1 - 10s] [POINT 2 - 10s] [POINT 3 - 10s] [CTA - 5s]"
        ),
        "meme": (
            "Meme text only. Format: TOP TEXT: ... / BOTTOM TEXT: ... "
            "Keep it punchy, relatable, and funny."
        ),
        "newsletter": (
            "200-300 words. Subject line + body. "
            "Hook → 3 key insights → one actionable takeaway → sign-off."
        ),
    }

    @classmethod
    def _parse_allowed_users(cls):
        """Parse ALLOWED_USERS from comma-separated env var."""
        raw = os.getenv("ALLOWED_USERS", "")
        if raw.strip():
            cls.ALLOWED_USERS = [int(uid.strip()) for uid in raw.split(",") if uid.strip()]

    @classmethod
    def validate(cls):
        """Validate critical configuration on startup."""
        cls._parse_allowed_users()

        warnings = []
        errors = []

        # Critical
        if not cls.TELEGRAM_TOKEN:
            errors.append("TELEGRAM_TOKEN is required")
        if not cls.GOOGLE_API_KEY:
            warnings.append("GOOGLE_API_KEY missing — AI features will be disabled")

        # Optional but important
        if not cls.TELEGRAM_CHAT_ID:
            warnings.append("TELEGRAM_CHAT_ID not set — chat ID security check disabled")
        if not cls.ALLOWED_USERS:
            warnings.append("ALLOWED_USERS not set — any Telegram user can interact with the bot")
        if not cls.WEBHOOK_SECRET:
            warnings.append("WEBHOOK_SECRET not set — webhook requests won't be verified")

        # X / Twitter — optional
        if not all([cls.X_API_KEY, cls.X_API_SECRET, cls.X_ACCESS_TOKEN, cls.X_ACCESS_TOKEN_SECRET]):
            warnings.append("X_API_KEY credentials not fully set — X publishing will be unavailable")

        for w in warnings:
            logger.warning(f"⚠️  Config: {w}")
        for e in errors:
            logger.error(f"❌ Config: {e}")

        if errors:
            logger.error("Fatal configuration errors. Exiting.")
            sys.exit(1)

        logger.info("✅ Configuration validated successfully")
