"""
SQLAlchemy database models for job tracking, content caching, and session management.
Uses SQLite for zero-infrastructure deployment.

KAVI Extended: adds ApprovedContent, Correction, EngagementMetric tables.
Extends Job and UserSession with KAVI-specific columns.
"""

import os
import json
import hashlib
import logging
from datetime import datetime, timezone, timedelta

from sqlalchemy import (
    create_engine, Column, Integer, String, Text, DateTime,
    Boolean, Float, ForeignKey, Index
)
from sqlalchemy.orm import declarative_base, sessionmaker
from config.settings import Config

logger = logging.getLogger(__name__)

Base = declarative_base()


class Job(Base):
    """Tracks every content generation job from input to publishing."""
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, index=True)
    status = Column(String(50), default="pending", index=True)
    # Status flow: pending → processing → generated → publishing → published / failed
    input_type = Column(String(20))  # text, voice, photo, url
    input_text = Column(Text)
    content_json = Column(Text)  # Stored as JSON string
    platform_targets = Column(String(200))  # comma-separated: linkedin,instagram,community
    error_logs = Column(Text, default="")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    published_at = Column(DateTime, nullable=True)

    # KAVI extensions
    account_id = Column(String(50), default="beewquant")
    platform = Column(String(50), default="telegram")
    format_type = Column(String(50), default="post")

    def set_content(self, content_dict: dict):
        self.content_json = json.dumps(content_dict)

    def get_content(self) -> dict:
        return json.loads(self.content_json) if self.content_json else {}

    def __repr__(self):
        return f"<Job #{self.id} [{self.status}] user={self.user_id}>"


class ContentCache(Base):
    """Cache layer to avoid re-processing identical inputs.
    Used ONLY by the generic pipeline.process() flow — not by KAVI flows.
    """
    __tablename__ = "content_cache"

    id = Column(Integer, primary_key=True, autoincrement=True)
    input_hash = Column(String(64), unique=True, index=True)
    content_json = Column(Text)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    @staticmethod
    def hash_input(text: str) -> str:
        return hashlib.sha256(text.strip().lower().encode()).hexdigest()

    def get_content(self) -> dict:
        return json.loads(self.content_json) if self.content_json else {}


class UserSession(Base):
    """Database-backed session state — replaces in-memory pending_posts dict."""
    __tablename__ = "user_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(Integer, unique=True, index=True)
    pending_post_json = Column(Text)  # Full post data as JSON
    stage = Column(String(30), default="idle")
    # KAVI stages: idle, select_account, select_platform, select_format,
    #              awaiting_topic, processing, preview, awaiting_correction,
    #              publishing, error
    job_id = Column(Integer, nullable=True)  # Link to associated Job
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

    # KAVI extensions
    account_id = Column(String(50), default="beewquant")
    platform = Column(String(50), default="linkedin")
    format_type = Column(String(50), default="post")
    draft_version = Column(Integer, default=1)
    original_draft = Column(Text, nullable=True)   # first draft before corrections
    correction_text = Column(Text, nullable=True)  # pending correction instruction

    def set_post(self, post_dict: dict):
        self.pending_post_json = json.dumps(post_dict)

    def get_post(self) -> dict:
        return json.loads(self.pending_post_json) if self.pending_post_json else {}


class Analytics(Base):
    """Track publishing activity and performance."""
    __tablename__ = "analytics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(Integer)
    platform = Column(String(50))
    action = Column(String(50))  # published, failed, retry
    details = Column(Text, default="")
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


# ─── KAVI-Specific Models ──────────────────────────────────────

class ApprovedContent(Base):
    """
    Style memory per account — stores approved posts for future prompt injection.
    Used ONLY by KAVI flows. Separate from ContentCache.
    """
    __tablename__ = "approved_content"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(String(50), nullable=False)
    platform = Column(String(50), nullable=False)
    format_type = Column(String(50), nullable=False)
    text = Column(Text, nullable=False)
    topic = Column(String(200), nullable=True)   # topic tag for repetition check
    corrections_count = Column(Integer, default=0)
    engagement_score = Column(Float, nullable=True)  # filled after 48h scoring
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        Index("ix_approved_account_platform", "account_id", "platform"),
    )


class Correction(Base):
    """
    Training data log — stores original draft + instruction + revised draft.
    Only written on successful revision (never on failure).
    """
    __tablename__ = "corrections"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=True)
    account_id = Column(String(50), nullable=False)
    platform = Column(String(50), nullable=False)
    original = Column(Text, nullable=False)     # first draft text
    instruction = Column(Text, nullable=False)  # what the user said to change
    revised = Column(Text, nullable=False)      # revised draft text
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


class EngagementMetric(Base):
    """48-hour performance metrics per approved post."""
    __tablename__ = "engagement_metrics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(String(50), nullable=False)
    platform = Column(String(50), nullable=False)
    approved_id = Column(Integer, ForeignKey("approved_content.id"), nullable=True)
    likes = Column(Integer, default=0)
    comments = Column(Integer, default=0)
    shares = Column(Integer, default=0)
    saves = Column(Integer, default=0)
    impressions = Column(Integer, default=0)
    score = Column(Float, nullable=True)   # computed score 0-100
    measured_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))


# ─── Database Engine Setup ────────────────────────────────────

def get_engine():
    """Create SQLAlchemy engine, ensuring the data directory exists."""
    db_url = Config.DATABASE_URL
    if db_url.startswith("sqlite:///"):
        # Extract path and ensure directory exists
        db_path = db_url.replace("sqlite:///", "")
        db_dir = os.path.dirname(db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
    return create_engine(db_url, echo=False)


def init_db():
    """Create all tables if they don't exist."""
    engine = get_engine()
    Base.metadata.create_all(engine)
    logger.info("✅ Database initialized")
    return engine


def get_session_factory():
    """Get a sessionmaker bound to the engine."""
    engine = get_engine()
    return sessionmaker(bind=engine)


# ─── Session Store ────────────────────────────────────────────

class SessionStore:
    """
    Database-backed session store with KAVI-specific helpers.
    Provides style memory, correction logging, and repetition checking.
    """

    def __init__(self):
        self._factory = None

    def _get_factory(self):
        if self._factory is None:
            self._factory = get_session_factory()
        return self._factory

    # ── Core Session Methods ──────────────────────────────────

    def get_session(self, chat_id: int) -> dict | None:
        """Retrieve a pending post session for a chat ID."""
        factory = self._get_factory()
        with factory() as db:
            session = db.query(UserSession).filter_by(chat_id=chat_id).first()
            if session:
                post = session.get_post()
                post["_stage"] = session.stage
                post["_job_id"] = session.job_id
                post["_account_id"] = session.account_id
                post["_platform"] = session.platform
                post["_format_type"] = session.format_type
                post["_draft_version"] = session.draft_version
                post["_original_draft"] = session.original_draft
                post["_correction_text"] = session.correction_text
                return post
        return None

    def save_session(self, chat_id: int, post_data: dict, stage: str = "preview",
                     job_id: int = None, account_id: str = None, platform: str = None,
                     format_type: str = None, draft_version: int = None,
                     original_draft: str = None, correction_text: str = None):
        """Save or update a pending post session."""
        factory = self._get_factory()
        with factory() as db:
            session = db.query(UserSession).filter_by(chat_id=chat_id).first()
            if session:
                session.set_post(post_data)
                session.stage = stage
                if job_id is not None:
                    session.job_id = job_id
                if account_id is not None:
                    session.account_id = account_id
                if platform is not None:
                    session.platform = platform
                if format_type is not None:
                    session.format_type = format_type
                if draft_version is not None:
                    session.draft_version = draft_version
                if original_draft is not None:
                    session.original_draft = original_draft
                if correction_text is not None:
                    session.correction_text = correction_text
            else:
                session = UserSession(
                    chat_id=chat_id, stage=stage, job_id=job_id,
                    account_id=account_id or "beewquant",
                    platform=platform or "linkedin",
                    format_type=format_type or "post",
                    draft_version=draft_version or 1,
                    original_draft=original_draft,
                    correction_text=correction_text,
                )
                session.set_post(post_data)
                db.add(session)
            db.commit()
            logger.debug(f"Session saved for chat_id={chat_id}")

    def update_stage(self, chat_id: int, stage: str):
        """Update only the stage of an existing session."""
        factory = self._get_factory()
        with factory() as db:
            session = db.query(UserSession).filter_by(chat_id=chat_id).first()
            if session:
                session.stage = stage
                db.commit()

    def delete_session(self, chat_id: int):
        """Delete a pending post session."""
        factory = self._get_factory()
        with factory() as db:
            session = db.query(UserSession).filter_by(chat_id=chat_id).first()
            if session:
                db.delete(session)
                db.commit()
                logger.debug(f"Session deleted for chat_id={chat_id}")

    def update_session_field(self, chat_id: int, **kwargs):
        """Update arbitrary fields on the UserSession row."""
        factory = self._get_factory()
        with factory() as db:
            session = db.query(UserSession).filter_by(chat_id=chat_id).first()
            if session:
                for key, value in kwargs.items():
                    if hasattr(session, key):
                        setattr(session, key, value)
                db.commit()

    def get_stale_processing_sessions(self, timeout_seconds: int = 120) -> list[dict]:
        """Return sessions stuck in 'processing' for longer than timeout_seconds."""
        factory = self._get_factory()
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=timeout_seconds)
        with factory() as db:
            sessions = db.query(UserSession).filter(
                UserSession.stage == "processing",
                UserSession.updated_at < cutoff
            ).all()
            return [{"chat_id": s.chat_id} for s in sessions]

    # ── KAVI-Specific Methods ─────────────────────────────────

    def get_style_memory(self, account_id: str, platform: str, limit: int = 5) -> list[str]:
        """
        Return the top `limit` approved posts for this account+platform,
        ordered by engagement_score DESC (nulls last).
        Used to inject style examples into generation prompts.
        """
        factory = self._get_factory()
        with factory() as db:
            rows = (
                db.query(ApprovedContent)
                .filter_by(account_id=account_id, platform=platform)
                .order_by(
                    ApprovedContent.engagement_score.desc().nullslast()
                )
                .limit(limit)
                .all()
            )
            return [r.text for r in rows]

    def log_correction(self, job_id: int, account_id: str, platform: str,
                       original: str, instruction: str, revised: str):
        """
        Insert a Correction row (training data).
        Only called on successful revision — never on failure.
        """
        factory = self._get_factory()
        with factory() as db:
            correction = Correction(
                job_id=job_id,
                account_id=account_id,
                platform=platform,
                original=original,
                instruction=instruction,
                revised=revised,
            )
            db.add(correction)
            db.commit()
            logger.info(f"Correction logged for account={account_id}, platform={platform}")

    def log_approved(self, account_id: str, platform: str, format_type: str,
                     text: str, topic: str, corrections_count: int = 0) -> int:
        """
        Insert an ApprovedContent row (style memory entry).
        Returns the new row's id.
        """
        factory = self._get_factory()
        with factory() as db:
            approved = ApprovedContent(
                account_id=account_id,
                platform=platform,
                format_type=format_type,
                text=text,
                topic=topic,
                corrections_count=corrections_count,
            )
            db.add(approved)
            db.commit()
            logger.info(f"Approved content logged: account={account_id}, platform={platform}")
            return approved.id

    def check_repetition(self, account_id: str, topic: str, days: int = 7) -> bool:
        """
        Return True if a similar topic was approved for this account
        within the last `days` days.

        EXACT MATCHING ALGORITHM:
        Step 1: Tokenise incoming topic — words longer than 4 chars.
        Step 2: If no keywords, return False (too vague).
        Step 3: Query recent approved content for this account.
        Step 4: For each recent topic, count overlapping keywords.
        Step 5: If 2+ keywords overlap with any single row, return True.
        """
        # Step 1: Tokenise
        keywords = [w.lower() for w in topic.split() if len(w) > 4]

        # Step 2: Too vague → let it through
        if not keywords:
            return False

        # Step 3: Query recent rows
        factory = self._get_factory()
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        with factory() as db:
            rows = (
                db.query(ApprovedContent)
                .filter(
                    ApprovedContent.account_id == account_id,
                    ApprovedContent.created_at >= cutoff,
                    ApprovedContent.topic.isnot(None),
                )
                .all()
            )

        # Step 4 & 5: Compare keywords
        for row in rows:
            recent_keywords = {w.lower() for w in row.topic.split() if len(w) > 4}
            overlap = sum(1 for kw in keywords if kw in recent_keywords)
            if overlap >= 2:
                return True

        return False


# Singleton session store instance
session_store = SessionStore()
