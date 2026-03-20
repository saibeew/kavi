"""
Gemini-powered content generation engine.
Moved from src/engine.py with improved prompt structure and error handling.

KAVI Extended: adds generate_kavi_content(), generate_revision(), generate_weekly_report().
  - generate_kavi_content  → Flash model (fast, cheap — runs per post)
  - generate_revision      → Flash model (fast, cheap — high-frequency)
  - generate_weekly_report → Pro model  (quality — runs once per week)
"""

import re
import json
import logging
import time
import google.generativeai as genai
from config.settings import Config
from core.retry import retry_with_backoff

logger = logging.getLogger(__name__)


class GeminiEngine:
    """Content generation using Google Gemini."""

    def __init__(self):
        self._initialize()

    def _initialize(self):
        if not Config.GOOGLE_API_KEY:
            logger.warning("GOOGLE_API_KEY missing — AI features disabled")
            self.model = None
            return
        genai.configure(api_key=Config.GOOGLE_API_KEY)
        self.model = genai.GenerativeModel(
            model_name=Config.GEMINI_MODEL,
            generation_config={"response_mime_type": "application/json"}
        )
        logger.info(f"✅ Gemini initialized with model: {Config.GEMINI_MODEL}")

    @retry_with_backoff(max_attempts=3, base_delay=2.0)
    def generate_content(self, news_input: str) -> dict:
        """Generate multi-platform content from news input."""
        if not self.model:
            raise RuntimeError("Gemini model not initialized — check GOOGLE_API_KEY")

        is_community_only = news_input.strip().upper().startswith("[COMMUNITY]")

        prompt = self._build_prompt(news_input, is_community_only)

        response = self.model.generate_content(prompt)
        result = json.loads(response.text)
        logger.info(f"✅ Content generated (community_only={is_community_only})")
        return result

    def _build_prompt(self, news_input: str, is_community_only: bool) -> str:
        """Build optimized prompt using PromptBuilder templates."""
        from ai.prompt_builder import SYSTEM_PROMPT, MAIN_TASK_PROMPT, COMMUNITY_ONLY_PROMPT

        if is_community_only:
            task = COMMUNITY_ONLY_PROMPT.format(news_input=news_input)
        else:
            task = MAIN_TASK_PROMPT.format(
                is_community_only="false",
                news_input=news_input
            )

        return f"{SYSTEM_PROMPT}\n\n{task}"

    # ─── KAVI Methods ─────────────────────────────────────────

    def generate_kavi_content(
        self,
        topic: str,
        account_id: str,
        platform: str,
        format_type: str,
        style_examples: list | None = None,
    ) -> str:
        """
        Generate brand-aware content for a specific KAVI account, platform, and format.

        Uses Flash model (Config.GEMINI_MODEL) — fast and cost-effective for
        per-post generation.

        Args:
            topic:         The raw topic, input text, or extracted content.
            account_id:    KAVI account key (e.g. "beewquant").
            platform:      Target platform (e.g. "linkedin").
            format_type:   Content format (e.g. "post", "thread").
            style_examples: Optional list of approved post texts for style injection.

        Returns:
            Raw post text (not JSON — just the content string).

        Raises:
            RuntimeError: If model is not initialized.
            Exception:    On all other AI failures after one retry.
        """
        if not Config.GOOGLE_API_KEY:
            raise RuntimeError("GOOGLE_API_KEY missing — AI features disabled")

        from ai.prompt_builder import build_kavi_prompt

        system_prompt = build_kavi_prompt(account_id, platform, format_type, style_examples)
        user_message = f"Topic / Input:\n{topic}"

        try:
            # Handle JSON output for carousels
            generation_config = {}
            if format_type == "carousel":
                generation_config = {"response_mime_type": "application/json"}
                # Reinforce JSON requirement for carousels
                carousel_prompt = system_prompt + """

IMPORTANT: For carousel format, respond with valid JSON only:
{
  "content_text": "SLIDE 1: ...\\nSLIDE 2: ...\\nSLIDE 3: ...",
  "carousel_slides": ["slide 1 text", "slide 2 text", "slide 3 text"],
  "image_prompts": [
    "minimalist finance graphic, dark background, gold accent, themes for slide 1",
    "minimalist finance graphic, dark background, gold accent, themes for slide 2"
  ]
}
No preamble. No markdown code blocks. Raw JSON only."""
                system_prompt = carousel_prompt

            def generate_and_parse():
                flash_model = genai.GenerativeModel(
                    model_name=Config.get_gemini_model(),
                    system_instruction=system_prompt,
                    generation_config=generation_config if generation_config else None,
                )
                response = flash_model.generate_content(user_message)
                text = response.text.strip()
                logger.debug(f"🔍 Raw AI response ({format_type}):\n{text}")

                if format_type == "carousel":
                    try:
                        cleaned = self._clean_json(text)
                        return json.loads(cleaned)
                    except json.JSONDecodeError:
                        return {"content_text": text, "carousel_slides": [], "image_prompts": []}
                return text

            for attempt in range(3):
                try:
                    return generate_and_parse()
                except Exception as e:
                    if "429" in str(e) and attempt < 2:
                        logger.warning(f"⚠️ Rate limit hit. Retrying in {2**attempt}s...")
                        time.sleep(2**attempt)
                        continue
                    if attempt == 2:
                        logger.error(f"❌ KAVI generation failed after 3 attempts: {e}")
                        raise
                    time.sleep(1)
        except Exception as e:
            logger.error(f"❌ KAVI generation error: {e}")
            raise

    def _clean_json(self, text: str) -> str:
        """Remove markdown code blocks and extra text around JSON."""
        # 1. Remove ```json ... ``` blocks
        text = re.sub(r"```json\s*", "", text)
        text = re.sub(r"```\s*", "", text)
        
        # 2. Find first { and last }
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1:
            return text[start:end+1]
        return text.strip()

    def generate_revision(self, original: str, instruction: str) -> str:
        """
        Revise an existing draft based on a correction instruction.

        Uses Flash model (Config.GEMINI_MODEL) — revisions are high-frequency.

        Args:
            original:    The current draft text.
            instruction: What the user wants changed.

        Returns:
            Revised post text string.
        """
        if not Config.GOOGLE_API_KEY:
            raise RuntimeError("GOOGLE_API_KEY missing — AI features disabled")

        from ai.prompt_builder import build_revision_prompt

        prompt = build_revision_prompt(original, instruction)

        flash_model = genai.GenerativeModel(model_name=Config.get_gemini_model())
        response = flash_model.generate_content(prompt)
        revised = response.text.strip()
        logger.info("✅ KAVI revision generated")
        return revised

    def generate_weekly_report(self, stats: dict) -> str:
        """
        Generate a founder briefing for the weekly analytics report.

        Uses Pro model (Config.GEMINI_PRO_MODEL) — quality matters more than
        cost here; this runs only once per week.

        Args:
            stats: Weekly stats dict from analytics.get_weekly_stats().

        Returns:
            Report text string in plain text.
        """
        if not Config.GOOGLE_API_KEY:
            raise RuntimeError("GOOGLE_API_KEY missing — AI features disabled")

        from ai.prompt_builder import build_weekly_report_prompt

        prompt = build_weekly_report_prompt(stats)

        # Use Pro model for quality — this runs once per week
        pro_model = genai.GenerativeModel(model_name=Config.get_gemini_pro_model())
        response = pro_model.generate_content(prompt)
        report = response.text.strip()
        logger.info("✅ KAVI weekly report generated")
        return report
