"""
KAVI Bot Handlers — full conversation-flow handler for the KAVI multi-account content engine.

Conversation stages:
  idle                → waiting for /start or any message
  select_account      → showing account selection buttons
  select_platform     → showing platform buttons for chosen account
  select_format       → showing format buttons
  awaiting_topic      → waiting for user to type the topic/input
  processing          → job submitted, waiting for AI
  preview             → showing draft with approve/edit/cancel buttons
  awaiting_correction → user clicked Edit, waiting for correction text
  publishing          → confirm clicked, publishing in progress
  error               → task failed, user must retry or cancel
"""

import logging
import re

from config.settings import Config
from database.models import session_store, get_session_factory, ApprovedContent, Correction
from ai.gemini_engine import GeminiEngine
from core.pipeline import ContentPipeline
from core.analytics import AnalyticsEngine
from publishers.telegram import TelegramClient
from publishers.linkedin import LinkedInClient
from publishers.instagram import InstagramClient
from publishers.discord import DiscordClient
from publishers.x import XClient
from security.auth import is_user_allowed, sanitize_text_input
from security.rate_limit import rate_limiter
from task_queue.worker import task_worker
from task_queue.tasks import Task, TaskType
from inputs.transcriber import AudioTranscriber
from inputs.image_parser import ImageParser
from inputs.link_scraper import LinkScraper

logger = logging.getLogger(__name__)


# ─── Module-level singletons ──────────────────────────────────

_pipeline = None
_tg_client = None
_linkedin_client = None
_instagram_client = None
_discord_client = None
_x_client = None
_transcriber = None
_image_parser = None
_link_scraper = None
_analytics_engine = None
_gemini_engine = None


def _get_pipeline() -> ContentPipeline:
    global _pipeline
    if _pipeline is None:
        _pipeline = ContentPipeline()
    return _pipeline


def _get_tg() -> TelegramClient:
    global _tg_client
    if _tg_client is None:
        _tg_client = TelegramClient()
    return _tg_client


def _get_x() -> XClient:
    global _x_client
    if _x_client is None:
        _x_client = XClient()
    return _x_client


def _get_analytics() -> AnalyticsEngine:
    global _analytics_engine
    if _analytics_engine is None:
        _analytics_engine = AnalyticsEngine()
    return _analytics_engine


# ─── Helpers ──────────────────────────────────────────────────

def _send(chat_id: int, text: str, keyboard=None):
    """Send a message to the user via the listener bot token."""
    token = Config.TELEGRAM_TOKEN
    _get_tg().send_to_publisher(text, publisher_token=token, chat_id=chat_id, reply_markup=keyboard)


def _edit_message(chat_id: int, message_id: int, text: str, keyboard=None):
    """Edit an existing message."""
    token = Config.TELEGRAM_TOKEN
    _get_tg().edit_message_text(
        text, message_id, reply_markup=keyboard, chat_id=chat_id, token=token
    )


def _account_keyboard():
    """Build the account selection inline keyboard."""
    accounts = Config.KAVI_ACCOUNTS
    buttons = []
    row = []
    for account_id, acc in accounts.items():
        row.append({"text": acc["name"], "callback_data": f"account_{account_id}"})
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([{"text": "❌ Cancel", "callback_data": "kavi_cancel"}])
    return {"inline_keyboard": buttons}


def _platform_keyboard(account_id: str):
    """Build platform selection keyboard for a given account."""
    platforms = Config.KAVI_ACCOUNTS.get(account_id, {}).get("platforms", [])
    # Map to pretty label
    labels = {
        "linkedin": "LinkedIn", "x": "X / Twitter", "instagram": "Instagram",
        "telegram": "Telegram", "youtube": "YouTube", "discord": "Discord",
    }
    buttons = [[{"text": labels.get(p, p.title()), "callback_data": f"platform_{p}"}]
               for p in platforms]
    buttons.append([
        {"text": "← Back", "callback_data": "kavi_back_account"},
        {"text": "❌ Cancel", "callback_data": "kavi_cancel"},
    ])
    return {"inline_keyboard": buttons}


def _format_keyboard():
    """Build format selection keyboard."""
    formats = [
        ("post", "📝 Post"),
        ("thread", "🧵 Thread"),
        ("carousel", "🎠 Carousel"),
        ("reel_script", "🎬 Reel Script"),
        ("meme", "😂 Meme"),
        ("newsletter", "📧 Newsletter"),
    ]
    buttons = [[{"text": label, "callback_data": f"format_{key}"}] for key, label in formats]
    buttons.append([
        {"text": "← Back", "callback_data": "kavi_back_platform"},
        {"text": "❌ Cancel", "callback_data": "kavi_cancel"},
    ])
    return {"inline_keyboard": buttons}


def _preview_keyboard():
    """Build preview action keyboard."""
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Approve & Publish", "callback_data": "kavi_approve"},
                {"text": "✍️ Edit", "callback_data": "kavi_edit"},
            ],
            [
                {"text": "🔄 Regenerate", "callback_data": "kavi_regen"},
                {"text": "❌ Cancel", "callback_data": "kavi_cancel"},
            ],
        ]
    }


def _format_preview(account_id: str, platform: str, format_type: str,
                     draft: str, version: int) -> str:
    """Format the preview message block."""
    acc = Config.KAVI_ACCOUNTS.get(account_id, {})
    acc_name = acc.get("name", account_id)
    platform_label = platform.title()
    format_label = format_type.replace("_", " ").title()
    bar = "━" * 24
    return (
        f"{bar}\n"
        f"🏷 Account: {acc_name}\n"
        f"📱 Platform: {platform_label}\n"
        f"📄 Format: {format_label}\n"
        f"✏️ Draft v{version}\n"
        f"{bar}\n\n"
        f"{draft}\n\n"
        f"{bar}"
    )


# ─── Security Guard ───────────────────────────────────────────

def _security_check(message: dict) -> bool:
    """
    Returns True if the message passes all security checks.
    Sends deny messages automatically if security fails.
    """
    chat_id = message.get("chat", {}).get("id")
    user_id = message.get("from", {}).get("id", chat_id)

    if Config.TELEGRAM_CHAT_ID and str(chat_id) != str(Config.TELEGRAM_CHAT_ID):
        logger.warning(f"🛑 Blocked: chat_id={chat_id} != configured={Config.TELEGRAM_CHAT_ID}")
        return False

    if not is_user_allowed(user_id):
        _send(chat_id, "🛑 *Access Denied.* You are not authorized to use this bot.")
        return False

    allowed, _ = rate_limiter.check(user_id)
    if not allowed:
        _send(chat_id, "⏳ *Rate limit reached.* Please wait a moment before sending more requests.")
        return False

    return True


# ─── Input Processing ─────────────────────────────────────────

def _extract_topic(message: dict, chat_id: int) -> str | None:
    """
    Extract topic text from text, voice, photo, or URL message.
    Returns None if extraction fails.
    """
    token = Config.TELEGRAM_TOKEN
    tg = _get_tg()

    if "voice" in message:
        _send(chat_id, "🎤 *Voice note detected. Transcribing...*")
        try:
            global _transcriber
            if _transcriber is None:
                _transcriber = AudioTranscriber()
            file_info = tg.get_file(message["voice"]["file_id"], token=token)
            local_path = tg.download_file(file_info["file_path"], "temp_voice.ogg", token=token)
            topic = _transcriber.transcribe(local_path)
            _send(chat_id, f'📝 *Transcribed:* "{topic[:100]}..."')
            return topic
        except Exception as e:
            logger.error(f"Transcription failed: {e}")
            _send(chat_id, f"❌ Transcription failed: {e}")
            return None

    elif "photo" in message:
        _send(chat_id, "🖼️ *Photo detected. Analyzing...*")
        try:
            global _image_parser
            if _image_parser is None:
                _image_parser = ImageParser()
            photo = message["photo"][-1]
            file_info = tg.get_file(photo["file_id"], token=token)
            local_path = tg.download_file(file_info["file_path"], "temp_vision.jpg", token=token)
            topic = _image_parser.analyze_image(local_path)
            _send(chat_id, f'👁️ *Analysis:* "{topic[:100]}..."')
            return topic
        except Exception as e:
            logger.error(f"Image analysis failed: {e}")
            _send(chat_id, f"❌ Image analysis failed: {e}")
            return None

    elif "text" in message:
        text = message["text"]
        urls = re.findall(
            r'http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\\(\\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+',
            text
        )
        if urls:
            _send(chat_id, f"🔗 *URL detected. Scraping {urls[0]}...*")
            try:
                global _link_scraper
                if _link_scraper is None:
                    _link_scraper = LinkScraper()
                return _link_scraper.scrape(urls[0])
            except Exception as e:
                logger.error(f"Link scraping failed: {e}")
                _send(chat_id, f"❌ Link scraping failed: {e}")
                return text  # fall back to raw URL text
        return text

    return None


# ─── Command Handlers ─────────────────────────────────────────

def _handle_start(chat_id: int):
    """Handle /start — show welcome + account selection."""
    session_store.delete_session(chat_id)
    _send(
        chat_id,
        "👋 *Welcome to KAVI — Beew Quant's content engine.*\n\n"
        "Which account would you like to create content for?",
        keyboard=_account_keyboard(),
    )
    session_store.save_session(chat_id, {}, stage="select_account")


def _handle_cancel(chat_id: int):
    """Handle /cancel — reset to idle."""
    session_store.delete_session(chat_id)
    _send(chat_id, "❌ *Cancelled.* Use /start to begin again.")


def _handle_status(chat_id: int):
    """Handle /status — show current session state and style memory counts."""
    sess = session_store.get_session(chat_id)
    factory = get_session_factory()
    from sqlalchemy import func
    with factory() as db:
        counts = dict(db.query(
            ApprovedContent.account_id,
            func.count(ApprovedContent.id)
        ).group_by(ApprovedContent.account_id).all())

    if sess:
        account_id = sess.get("_account_id", "—")
        platform = sess.get("_platform", "—")
        fmt = sess.get("_format_type", "—")
        stage = sess.get("_stage", "—")
        msg = (
            f"📊 *KAVI Status*\n\n"
            f"Active Account: `{account_id}`\n"
            f"Platform: `{platform}`\n"
            f"Format: `{fmt}`\n"
            f"Stage: `{stage}`\n\n"
        )
    else:
        msg = "📊 *KAVI Status*\n\nNo active session.\n\n"

    mem_lines = "\n".join([f"  • `{acc}`: {cnt} posts" for acc, cnt in counts.items()])
    msg += f"*Style Memory:*\n{mem_lines or '  (empty)'}"
    _send(chat_id, msg)


def _handle_report(chat_id: int):
    """Handle /report — generate and send weekly founder briefing."""
    _send(chat_id, "📊 *Generating weekly report...* (this may take a moment)")
    try:
        report = _get_analytics().generate_weekly_report()
        _send(chat_id, f"📊 *KAVI Weekly Report*\n\n{report}")
    except Exception as e:
        logger.error(f"Report generation failed: {e}")
        _send(chat_id, f"❌ Report generation failed: {e}")


# ─── Callback Handlers ────────────────────────────────────────

def handle_kavi_callback(callback: dict):
    """Route inline keyboard callbacks to the appropriate handler."""
    chat_id = callback.get("message", {}).get("chat", {}).get("id")
    message_id = callback.get("message", {}).get("message_id")
    user_id = callback.get("from", {}).get("id")
    data = callback.get("data", "")

    if not chat_id:
        return

    logger.info(f"📲 Callback: chat_id={chat_id}, data={data}")

    # ── Account selection ──────────────────────────────────────
    if data.startswith("account_"):
        account_id = data[len("account_"):]
        if account_id not in Config.KAVI_ACCOUNTS:
            _send(chat_id, "⚠️ Unknown account. Use /start to begin.")
            return

        acc = Config.KAVI_ACCOUNTS[account_id]
        session_store.save_session(
            chat_id, {}, stage="select_platform", account_id=account_id
        )
        _send(
            chat_id,
            f"✅ *{acc['name']}* selected.\n\nChoose a platform:",
            keyboard=_platform_keyboard(account_id),
        )

    # ── Platform selection ─────────────────────────────────────
    elif data.startswith("platform_"):
        platform = data[len("platform_"):]
        sess = session_store.get_session(chat_id)
        account_id = (sess or {}).get("_account_id", "beewquant")
        session_store.save_session(
            chat_id, {}, stage="select_format",
            account_id=account_id, platform=platform
        )
        _send(
            chat_id,
            f"✅ *{platform.title()}* selected.\n\nChoose a format:",
            keyboard=_format_keyboard(),
        )

    # ── Format selection ───────────────────────────────────────
    elif data.startswith("format_"):
        format_type = data[len("format_"):]
        sess = session_store.get_session(chat_id)
        account_id = (sess or {}).get("_account_id", "beewquant")
        platform = (sess or {}).get("_platform", "linkedin")
        session_store.save_session(
            chat_id, {}, stage="awaiting_topic",
            account_id=account_id, platform=platform, format_type=format_type
        )
        _send(
            chat_id,
            "✏️ *Ready.* Send me your topic, input text, voice note, image, or URL.",
        )

    # ── Back to account selection ──────────────────────────────
    elif data == "kavi_back_account":
        session_store.save_session(chat_id, {}, stage="select_account")
        _send(chat_id, "Choose an account:", keyboard=_account_keyboard())

    # ── Back to platform selection ────────────────────────────
    elif data == "kavi_back_platform":
        sess = session_store.get_session(chat_id)
        account_id = (sess or {}).get("_account_id", "beewquant")
        session_store.save_session(
            chat_id, {}, stage="select_platform", account_id=account_id
        )
        _send(chat_id, "Choose a platform:", keyboard=_platform_keyboard(account_id))

    # ── Approve & Publish ──────────────────────────────────────
    elif data == "kavi_approve":
        _handle_approve(chat_id, user_id)

    # ── Edit ───────────────────────────────────────────────────
    elif data == "kavi_edit":
        session_store.update_stage(chat_id, "awaiting_correction")
        _send(
            chat_id,
            "✍️ *Tell me what to change:*\n\nExamples:\n"
            "• make it shorter\n"
            "• more casual tone\n"
            "• stronger hook\n"
            "• add a question at the end",
        )

    # ── Regenerate ─────────────────────────────────────────────
    elif data == "kavi_regen":
        sess = session_store.get_session(chat_id)
        if not sess:
            _send(chat_id, "⚠️ Session expired. Use /start to begin again.")
            return
        _submit_generation_task(
            chat_id=chat_id,
            user_id=user_id,
            topic=sess.get("_original_topic", ""),
            account_id=sess.get("_account_id", "beewquant"),
            platform=sess.get("_platform", "linkedin"),
            format_type=sess.get("_format_type", "post"),
        )

    # ── Cancel ─────────────────────────────────────────────────
    elif data == "kavi_cancel":
        session_store.delete_session(chat_id)
        try:
            _edit_message(chat_id, message_id, "❌ *Cancelled.*")
        except Exception:
            _send(chat_id, "❌ Cancelled.")

    else:
        logger.warning(f"⚠️ Unhandled callback data: {data}")


def _handle_approve(chat_id: int, user_id: int):
    """Handle the Approve & Publish button."""
    sess = session_store.get_session(chat_id)
    if not sess:
        _send(chat_id, "⚠️ Session expired. Use /start to begin again.")
        return

    draft = sess.get("_original_draft", "")
    account_id = sess.get("_account_id", "beewquant")
    platform = sess.get("_platform", "linkedin")
    format_type = sess.get("_format_type", "post")
    draft_version = sess.get("_draft_version", 1)
    original_topic = sess.get("_original_topic", draft[:50])
    corrections_count = max(0, draft_version - 1)
    image_paths = sess.get("image_paths", [])
    job_id = sess.get("_job_id")

    session_store.update_stage(chat_id, "publishing")
    _send(chat_id, f"🚀 *Publishing to {platform.title()}...*")

    try:
        # 1. Save to style memory
        approved_id = session_store.log_approved(
            account_id=account_id,
            platform=platform,
            format_type=format_type,
            text=draft,
            topic=original_topic[:200],
            corrections_count=corrections_count,
        )
        logger.info(f"✅ Saved to style memory: approved_id={approved_id}")

        # 2. Publish to the chosen platform
        _publish_to_platform(chat_id, platform, draft, account_id, image_paths)

        # 3. Record in analytics
        if job_id:
            _get_pipeline().record_publish(job_id, platform, True)

        # 4. Clear session and confirm
        session_store.delete_session(chat_id)
        _send(chat_id, f"✅ *Published to {platform.title()}.* Logged to style memory.")

    except Exception as e:
        logger.error(f"Publishing failed: {e}", exc_info=True)
        session_store.update_stage(chat_id, "preview")
        err_summary = str(e)[:200]
        _send(
            chat_id,
            f"❌ *Publishing to {platform} failed:* {err_summary}\n\n"
            "Your approved draft is still here. Tap ✅ to retry or ❌ Cancel to discard.",
            keyboard=_preview_keyboard(),
        )


def _publish_to_platform(chat_id: int, platform: str, text: str, account_id: str, image_paths: list = None):
    """Dispatch publishing to the correct platform client."""
    if platform == "linkedin":
        client = LinkedInClient()
        client.publish({"linkedin_post": text})

    elif platform == "x":
        x_client = _get_x()
        if not x_client.is_configured():
            _send(
                chat_id,
                "⚠️ *X/Twitter not configured.* "
                "Add X_API_KEY credentials to .env to enable.",
            )
            return
        x_client.post_tweet(text)

    elif platform == "instagram":
        client = InstagramClient()
        try:
            if image_paths:
                client.publish_carousel(image_paths, text)
            else:
                client.publish_photo("", text, [])
        except Exception as e:
            logger.warning(f"Instagram post failed: {e}")

    elif platform == "telegram":
        tg = _get_tg()
        if image_paths:
            tg.send_media_group(image_paths, caption=text, is_local=True)
        else:
            tg.send_community_post({"community_post": text}, token=Config.PUBLISHER_BOT_TOKEN or Config.TELEGRAM_TOKEN)

    elif platform == "discord":
        client = DiscordClient()
        client.send({"community_post": text})

    else:
        logger.warning(f"Platform '{platform}' not yet supported for direct publishing.")
        _send(chat_id, f"ℹ️ Direct publishing to *{platform}* not yet integrated. Content saved to style memory.")


# ─── Topic Submission ─────────────────────────────────────────

def _submit_generation_task(
    chat_id: int,
    user_id: int,
    topic: str,
    account_id: str,
    platform: str,
    format_type: str,
):
    """
    Submit a KAVI content generation task to the task worker.
    Handles the awaiting_topic → processing → preview flow.
    """
    topic = sanitize_text_input(topic)
    if not topic:
        _send(chat_id, "⚠️ Empty topic. Please send your content idea.")
        return

    # Repetition check — warn but don't block
    if session_store.check_repetition(account_id, topic, days=7):
        _send(
            chat_id,
            "⚠️ *Similar topic posted recently.* Continuing anyway — make sure your angle is fresh!",
        )

    session_store.save_session(
        chat_id, {"_original_topic": topic}, stage="processing",
        account_id=account_id, platform=platform, format_type=format_type,
        draft_version=1, original_draft=None,
    )
    _send(chat_id, "⚙️ *Generating content...* This usually takes 5-15 seconds.")

    def generation_callback(task):
        if task.status == "completed":
            res = task.result
            content_text = res.get("content_text", "")
            job_id = res.get("job_id")
            image_paths = res.get("image_paths", [])

            # Store draft in session
            session_store.save_session(
                chat_id,
                {"_original_topic": topic, "image_paths": image_paths},
                stage="preview",
                job_id=job_id,
                account_id=account_id,
                platform=platform,
                format_type=format_type,
                draft_version=1,
                original_draft=content_text,
            )

            # Show preview
            if image_paths:
                tg = _get_tg()
                tg.send_media_group(
                    image_paths, 
                    caption=f"🎨 *Generated Carousel slides* ({len(image_paths)})", 
                    is_local=True
                )

            preview_text = _format_preview(account_id, platform, format_type, content_text, 1)
            _send(chat_id, preview_text, keyboard=_preview_keyboard())

        else:
            # CASE 1: Generation failed
            error_summary = str(task.error)[:200] if task.error else "Unknown error"
            session_store.update_stage(chat_id, "awaiting_topic")
            _send(
                chat_id,
                f"❌ *Generation failed:* {error_summary}\n\n"
                "Send your topic again to retry, or /cancel to start over.",
            )

    pipeline = _get_pipeline()
    task = Task(
        TaskType.CONTENT_GENERATION,
        payload={"topic": topic, "account_id": account_id, "platform": platform,
                 "format_type": format_type, "user_id": user_id},
        user_id=user_id,
        chat_id=chat_id,
        callback=generation_callback,
    )
    task_worker.submit(task, pipeline.process_kavi, topic, account_id, platform, format_type, user_id)


def _submit_revision_task(
    chat_id: int,
    user_id: int,
    original_draft: str,
    correction_text: str,
    account_id: str,
    platform: str,
    format_type: str,
    job_id: int,
    draft_version: int,
    original_topic: str,
):
    """
    Submit a revision task to the task worker.
    Only saves Correction row on success (never on failure).
    """
    session_store.update_stage(chat_id, "processing")
    _send(chat_id, "🔄 *Revising draft...* Please wait.")

    def revision_callback(task):
        if task.status == "completed":
            revised_text = task.result

            # Only insert Correction row on SUCCESS (clean training data)
            try:
                session_store.log_correction(
                    job_id=job_id,
                    account_id=account_id,
                    platform=platform,
                    original=original_draft,
                    instruction=correction_text,
                    revised=revised_text,
                )
            except Exception as e:
                logger.warning(f"Failed to log correction (non-fatal): {e}")

            new_version = draft_version + 1

            # Update session original_draft to chain on next correction
            session_store.save_session(
                chat_id,
                {"_original_topic": original_topic},
                stage="preview",
                job_id=job_id,
                account_id=account_id,
                platform=platform,
                format_type=format_type,
                draft_version=new_version,
                original_draft=revised_text,
                correction_text=None,
            )

            # Show updated preview
            preview_text = _format_preview(
                account_id, platform, format_type, revised_text, new_version
            )
            _send(chat_id, preview_text, keyboard=_preview_keyboard())

        else:
            # CASE 2: Revision failed — do NOT insert Correction row
            session_store.update_stage(chat_id, "awaiting_correction")
            # Restore correction_text so user doesn't need to retype
            session_store.update_session_field(chat_id, correction_text=correction_text)
            _send(
                chat_id,
                "❌ *Revision failed.* Your original draft is unchanged.\n\n"
                "Send a new correction instruction or tap 🔄 Regenerate.",
                keyboard={"inline_keyboard": [
                    [{"text": "🔄 Regenerate", "callback_data": "kavi_regen"},
                     {"text": "❌ Cancel", "callback_data": "kavi_cancel"}]
                ]},
            )

    engine = GeminiEngine()
    task = Task(
        TaskType.CONTENT_GENERATION,
        payload={"original": original_draft, "instruction": correction_text},
        user_id=user_id,
        chat_id=chat_id,
        callback=revision_callback,
    )
    task_worker.submit(task, engine.generate_revision, original_draft, correction_text)


# ─── Main Entry Point ─────────────────────────────────────────

def handle_message(update: dict):
    """
    Main message handler — routes Telegram updates to the appropriate handler.
    
    Called from bot/main.py for every incoming update.
    """
    if not update:
        return

    # ── Callback query (button presses) ───────────────────────
    if "callback_query" in update:
        callback = update["callback_query"]
        handle_kavi_callback(callback)
        return

    # ── Regular message ───────────────────────────────────────
    message = update.get("message", {})
    if not message:
        return

    chat_id = message.get("chat", {}).get("id")
    user_id = message.get("from", {}).get("id", chat_id)

    if not chat_id:
        return

    # Security check
    if not _security_check(message):
        return

    text = message.get("text", "").strip()

    # ── Commands ───────────────────────────────────────────────
    if text.startswith("/start"):
        _handle_start(chat_id)
        return

    if text.startswith("/cancel"):
        _handle_cancel(chat_id)
        return

    if text.startswith("/status"):
        _handle_status(chat_id)
        return

    if text.startswith("/report"):
        _handle_report(chat_id)
        return

    # ── Session-based routing ──────────────────────────────────
    sess = session_store.get_session(chat_id)
    stage = (sess or {}).get("_stage", "idle")

    # CASE 4: Message while processing — don't submit a new job
    if stage == "processing":
        _send(chat_id, "⏳ *Still working on your previous request.* Please wait...")
        return

    # CASE 5: Unknown/corrupted state — reset
    if stage not in (
        "idle", "select_account", "select_platform", "select_format",
        "awaiting_topic", "preview", "awaiting_correction", "publishing", "error"
    ):
        session_store.delete_session(chat_id)
        _send(chat_id, "⚠️ Something went wrong. Starting fresh — use /start.")
        return

    # ── Stage: awaiting_topic ─────────────────────────────────
    if stage == "awaiting_topic":
        account_id = (sess or {}).get("_account_id", "beewquant")
        platform = (sess or {}).get("_platform", "linkedin")
        format_type = (sess or {}).get("_format_type", "post")

        topic = _extract_topic(message, chat_id)
        if not topic:
            return

        _submit_generation_task(
            chat_id=chat_id,
            user_id=user_id,
            topic=topic,
            account_id=account_id,
            platform=platform,
            format_type=format_type,
        )
        return

    # ── Stage: awaiting_correction ────────────────────────────
    if stage == "awaiting_correction" and text:
        correction_text = text
        account_id = (sess or {}).get("_account_id", "beewquant")
        platform = (sess or {}).get("_platform", "linkedin")
        format_type = (sess or {}).get("_format_type", "post")
        original_draft = (sess or {}).get("_original_draft", "")
        draft_version = (sess or {}).get("_draft_version", 1)
        job_id = (sess or {}).get("_job_id")
        original_topic = (sess or {}).get("_original_topic", "")

        if not original_draft:
            _send(chat_id, "⚠️ Could not find original draft. Use /start to begin again.")
            return

        _submit_revision_task(
            chat_id=chat_id,
            user_id=user_id,
            original_draft=original_draft,
            correction_text=correction_text,
            account_id=account_id,
            platform=platform,
            format_type=format_type,
            job_id=job_id,
            draft_version=draft_version,
            original_topic=original_topic,
        )
        return

    # ── Idle / unknown → prompt to /start ────────────────────
    if stage in ("idle", "select_account", "select_platform", "select_format"):
        # If they're in a selection stage and somehow sent text, nudge them
        if stage == "idle":
            _send(chat_id, "👋 Use /start to begin creating content with KAVI.")
        return

    # Fallback for unhandled stages
    _send(chat_id, "ℹ️ Use the buttons above, or /start to begin again.")
