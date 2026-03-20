"""
Content processing pipeline — coordinates the full input → content → media flow.
Integrates caching, job tracking, and parallel processing.

KAVI Extended: adds process_kavi() for brand-aware multi-account generation.
"""

import json
import logging
from datetime import datetime, timezone

from ai.gemini_engine import GeminiEngine
from media.image_engine import ImageEngine
from media.visual_processor import VisualProcessor
from database.models import Job, ContentCache, Analytics, get_session_factory, session_store

logger = logging.getLogger(__name__)

_SessionFactory = None


def _get_factory():
    global _SessionFactory
    if _SessionFactory is None:
        _SessionFactory = get_session_factory()
    return _SessionFactory


class ContentPipeline:
    """
    Full content processing pipeline:
    1. Check cache → 2. Generate content → 3. Generate images → 4. Overlay text
    Tracks job status throughout.
    """

    def __init__(self):
        self.engine = GeminiEngine()
        self.image_engine = ImageEngine()
        self.visual_processor = VisualProcessor()

    def process(self, input_text: str, user_id: int, input_type: str = "text") -> dict:
        """
        Run the full generic pipeline. Returns dict with 'content', 'image_urls', 'job_id'.
        """
        factory = _get_factory()

        # Create job record
        with factory() as db:
            job = Job(
                user_id=user_id,
                status="processing",
                input_type=input_type,
                input_text=input_text[:2000]  # Truncate for storage
            )
            db.add(job)
            db.commit()
            job_id = job.id

        try:
            # 1. Check cache
            content = self._check_cache(input_text)
            if content:
                logger.info(f"📦 Cache hit for job #{job_id}")
                self._update_job(job_id, "generated", content=content)
            else:
                # 2. Generate content
                content = self.engine.generate_content(input_text)
                self._save_cache(input_text, content)
                self._update_job(job_id, "generated", content=content)

            # 3. Generate images (if not community-only)
            final_media_paths = []
            if not content.get("is_community_only") and content.get("image_prompts"):
                logger.info(f"🎨 Generating images for job #{job_id}...")
                base_image_paths = self.image_engine.generate_carousel_images(content["image_prompts"])

                # 4. Overlay text
                if base_image_paths and content.get("carousel_slides"):
                    logger.info(f"✍️ Overlaying text for job #{job_id}...")
                    final_media_paths = self.visual_processor.process_carousel(
                        base_image_paths, content["carousel_slides"]
                    )


            self._update_job(job_id, "generated")
            return {
                "content": content,
                "image_urls": final_media_paths,
                "job_id": job_id
            }

        except Exception as e:
            self._update_job(job_id, "failed", error=str(e))
            raise

    def process_kavi(
        self,
        topic: str,
        account_id: str,
        platform: str,
        format_type: str,
        user_id: int,
    ) -> dict:
        """
        KAVI brand-aware content generation pipeline.

        Steps:
        1. Load style memory (top approved posts for account+platform).
        2. Call GeminiEngine.generate_kavi_content() with style examples.
        3. Track the job in the database.
        4. Return result dict.

        Args:
            topic:       Raw topic / input text.
            account_id:  KAVI account key (e.g. "beewquant").
            platform:    Target platform (e.g. "linkedin").
            format_type: Content format (e.g. "post").
            user_id:     Telegram user ID for job tracking.

        Returns:
            {
                "content_text": str,    # The generated post text
                "account_id":   str,
                "platform":     str,
                "format_type":  str,
                "job_id":       int,
            }
        """
        factory = _get_factory()

        # Create job record with KAVI fields
        with factory() as db:
            job = Job(
                user_id=user_id,
                status="processing",
                input_type="text",
                input_text=topic[:2000],
                account_id=account_id,
                platform=platform,
                format_type=format_type,
            )
            db.add(job)
            db.commit()
            job_id = job.id

        try:
            # 1. Load style memory
            style_examples = session_store.get_style_memory(account_id, platform, limit=5)
            logger.info(
                f"🧠 Style memory: {len(style_examples)} examples for {account_id}/{platform}"
            )

            # 2. Generate KAVI content
            res = self.engine.generate_kavi_content(
                topic=topic,
                account_id=account_id,
                platform=platform,
                format_type=format_type,
                style_examples=style_examples if style_examples else None,
            )

            content_text = res if isinstance(res, str) else res.get("content_text", "")
            image_paths = []

            # 3. Handle Carousel Image Generation
            if format_type == "carousel":
                if not isinstance(res, dict):
                    res = {"content_text": res, "carousel_slides": [], "image_prompts": []}
                
                content_text = res.get("content_text", "")
                image_prompts = res.get("image_prompts", [])
                carousel_slides = res.get("carousel_slides", [])

                if image_prompts:
                    logger.info(f"🎨 Generating {len(image_prompts)} carousel images...")
                    base_media = self.image_engine.generate_carousel_images(image_prompts)
                    
                    if base_media and carousel_slides:
                        logger.info(f"✍️ Overlaying text on {len(carousel_slides)} slides...")
                        image_paths = self.visual_processor.process_carousel(
                            base_media, carousel_slides
                        )
                    elif base_media:
                        # Images generated but no text overlay — use raw images
                        image_paths = base_media
                
                logger.info(f"📎 Carousel: {len(image_paths)} images ready")

            # 4. Update job
            self._update_job(job_id, "generated", content={"text": content_text})
            logger.info(f"✅ KAVI pipeline complete (job #{job_id})")

            return {
                "content_text": content_text,
                "image_paths": image_paths,
                "account_id": account_id,
                "platform": platform,
                "format_type": format_type,
                "job_id": job_id,
            }

        except Exception as e:
            self._update_job(job_id, "failed", error=str(e))
            raise

    def _check_cache(self, input_text: str) -> dict | None:
        """Check if we've already processed this input."""
        factory = _get_factory()
        input_hash = ContentCache.hash_input(input_text)
        with factory() as db:
            cached = db.query(ContentCache).filter_by(input_hash=input_hash).first()
            if cached:
                return cached.get_content()
        return None

    def _save_cache(self, input_text: str, content: dict):
        """Cache the generated content."""
        factory = _get_factory()
        input_hash = ContentCache.hash_input(input_text)
        with factory() as db:
            entry = ContentCache(
                input_hash=input_hash,
                content_json=json.dumps(content)
            )
            db.add(entry)
            db.commit()

    def _update_job(self, job_id: int, status: str, content: dict = None, error: str = None):
        """Update job status in database."""
        factory = _get_factory()
        with factory() as db:
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.status = status
                if content:
                    job.set_content(content)
                if error:
                    job.error_logs = (job.error_logs or "") + f"\n{error}"
                db.commit()

    def record_publish(self, job_id: int, platform: str, success: bool, details: str = ""):
        """Record a publishing event in analytics."""
        factory = _get_factory()
        with factory() as db:
            analytics = Analytics(
                job_id=job_id,
                platform=platform,
                action="published" if success else "failed",
                details=details
            )
            db.add(analytics)

            # Update job status
            job = db.query(Job).filter_by(id=job_id).first()
            if job and success:
                job.status = "published"
                job.published_at = datetime.now(timezone.utc)
            db.commit()

