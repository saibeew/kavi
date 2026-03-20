"""
KAVI Analytics Engine — performance scoring and weekly report generation.
"""

import logging
from datetime import datetime, timezone, timedelta

from database.models import (
    ApprovedContent, EngagementMetric, Analytics, Correction,
    get_session_factory, Job
)

logger = logging.getLogger(__name__)

_SessionFactory = None


def _get_factory():
    global _SessionFactory
    if _SessionFactory is None:
        _SessionFactory = get_session_factory()
    return _SessionFactory


def compute_score(
    likes: int,
    comments: int,
    shares: int,
    saves: int,
    impressions: int,
    followers: int = 0,
) -> float:
    """
    Compute the KAVI performance score for an approved post.

    Formula:
        engagement_rate  = (likes + comments + shares) / impressions   × 0.40
        save_rate        = saves / impressions                          × 0.20
        follow_conv      = followers_gained / impressions               × 0.25
        comment_quality  = min(comments / 10, 1.0)                     × 0.15
        score            = sum × 100 (capped at 100)

    Args:
        likes, comments, shares, saves: Raw engagement numbers.
        impressions: Total post impressions.
        followers: Followers gained attributed to this post (default 0).

    Returns:
        Score between 0.0 and 100.0 (rounded to 1 decimal place).
        Returns 0.0 if impressions == 0.
    """
    if impressions == 0:
        return 0.0

    engagement_rate = (likes + comments + shares) / impressions
    save_rate = saves / impressions
    follow_conversion = followers / impressions
    comment_quality = min(comments / 10, 1.0)

    raw_score = (
        engagement_rate * 0.40
        + save_rate * 0.20
        + follow_conversion * 0.25
        + comment_quality * 0.15
    ) * 100

    return round(min(raw_score, 100.0), 1)


def get_weekly_stats(days: int = 7) -> dict:
    """
    Query the database for the last `days` days and return a stats dict
    ready for the weekly founder briefing.

    Returns:
        {
            "week_label": str,
            "total_posts": int,
            "top_posts": list[dict],   # top 3 by engagement_score
            "follower_growth": dict,   # placeholder — needs platform APIs
            "correction_rate": float,  # corrections / total drafts × 100
            "best_format": str,
            "worst_account": str,
            "style_memory_counts": dict,
        }
    """
    factory = _get_factory()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)

    # Week label
    start_label = cutoff.strftime("%b %-d") if hasattr(cutoff, "strftime") else str(cutoff.date())
    end_label = now.strftime("%b %-d, %Y") if hasattr(now, "strftime") else str(now.date())
    try:
        start_label = cutoff.strftime("%b %d").lstrip("0")
        end_label = now.strftime("%b %d, %Y").lstrip("0")
    except Exception:
        pass
    week_label = f"{start_label} – {end_label}"

    with factory() as db:
        # Total successful publishes
        total_posts = (
            db.query(Analytics)
            .filter(
                Analytics.action == "published",
                Analytics.created_at >= cutoff,
            )
            .count()
        )

        # Top 3 approved posts by engagement score
        top_rows = (
            db.query(ApprovedContent)
            .filter(
                ApprovedContent.created_at >= cutoff,
                ApprovedContent.engagement_score.isnot(None),
            )
            .order_by(ApprovedContent.engagement_score.desc())
            .limit(3)
            .all()
        )
        top_posts = [
            {
                "account": r.account_id,
                "platform": r.platform,
                "score": r.engagement_score,
                "snippet": r.text[:80],
            }
            for r in top_rows
        ]

        # Correction rate: corrections this week / total drafts this week
        corrections_count = (
            db.query(Correction)
            .filter(Correction.created_at >= cutoff)
            .count()
        )
        total_drafts = (
            db.query(ApprovedContent)
            .filter(ApprovedContent.created_at >= cutoff)
            .count()
        )
        correction_rate = (
            (corrections_count / total_drafts * 100) if total_drafts > 0 else 0.0
        )

        # Best format by average engagement score
        best_format = "post"
        try:
            from sqlalchemy import func
            format_scores = (
                db.query(
                    ApprovedContent.format_type,
                    func.avg(ApprovedContent.engagement_score).label("avg_score"),
                )
                .filter(
                    ApprovedContent.created_at >= cutoff,
                    ApprovedContent.engagement_score.isnot(None),
                )
                .group_by(ApprovedContent.format_type)
                .order_by(func.avg(ApprovedContent.engagement_score).desc())
                .first()
            )
            if format_scores:
                best_format = format_scores[0]
        except Exception:
            pass

        # Worst account by average engagement score
        worst_account = "N/A"
        try:
            from sqlalchemy import func
            account_scores = (
                db.query(
                    ApprovedContent.account_id,
                    func.avg(ApprovedContent.engagement_score).label("avg_score"),
                )
                .filter(
                    ApprovedContent.created_at >= cutoff,
                    ApprovedContent.engagement_score.isnot(None),
                )
                .group_by(ApprovedContent.account_id)
                .order_by(func.avg(ApprovedContent.engagement_score).asc())
                .first()
            )
            if account_scores:
                worst_account = account_scores[0]
        except Exception:
            pass

        # Style memory counts per account
        style_memory_counts = {}
        try:
            from sqlalchemy import func
            counts = (
                db.query(
                    ApprovedContent.account_id,
                    func.count(ApprovedContent.id).label("cnt"),
                )
                .group_by(ApprovedContent.account_id)
                .all()
            )
            style_memory_counts = {row[0]: row[1] for row in counts}
        except Exception:
            pass

    return {
        "week_label": week_label,
        "total_posts": total_posts,
        "top_posts": top_posts,
        "follower_growth": {},  # Requires platform API connections
        "correction_rate": round(correction_rate, 1),
        "best_format": best_format,
        "worst_account": worst_account,
        "style_memory_counts": style_memory_counts,
    }


class AnalyticsEngine:
    """High-level analytics operations — scoring and report generation."""

    def generate_weekly_report(self) -> str:
        """
        Collect weekly stats from DB and ask Gemini Pro to write a
        founder briefing.

        Returns:
            Report text string (plain text, under 400 words).
        """
        from ai.gemini_engine import GeminiEngine

        stats = get_weekly_stats()
        engine = GeminiEngine()
        report = engine.generate_weekly_report(stats)
        logger.info("✅ Weekly KAVI report generated")
        return report

    def update_engagement_score(
        self,
        approved_id: int,
        account_id: str,
        platform: str,
        likes: int = 0,
        comments: int = 0,
        shares: int = 0,
        saves: int = 0,
        impressions: int = 0,
        followers: int = 0,
    ):
        """
        Compute and persist an engagement score for an approved post.
        Called after 48h when engagement data is available.
        """
        score = compute_score(likes, comments, shares, saves, impressions, followers)
        factory = _get_factory()
        with factory() as db:
            # Save metric row
            metric = EngagementMetric(
                account_id=account_id,
                platform=platform,
                approved_id=approved_id,
                likes=likes,
                comments=comments,
                shares=shares,
                saves=saves,
                impressions=impressions,
                score=score,
            )
            db.add(metric)

            # Update the ApprovedContent row's score
            approved = db.query(ApprovedContent).filter_by(id=approved_id).first()
            if approved:
                approved.engagement_score = score

            db.commit()
            logger.info(
                f"📊 Engagement score updated: approved_id={approved_id}, score={score}"
            )
        return score
