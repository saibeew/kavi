"""
Compatibility shim — re-exports the SessionStore singleton from database.models.

The `from database import session_store` pattern in orchestrator.py and other
existing files imports this module. Since the SessionStore class is now defined
in database.models (with KAVI extensions), we simply re-export the singleton here.

This means `session_store.get_session()`, `session_store.save_session()`, etc.
all call methods on the SessionStore instance — both legacy callers and KAVI
callers work transparently.
"""

from database.models import session_store as _store  # noqa: F401


def get_session(chat_id: int) -> dict | None:
    """Retrieve a pending post session. Delegates to SessionStore singleton."""
    return _store.get_session(chat_id)


def save_session(chat_id: int, post_data: dict, stage: str = "preview", job_id: int = None):
    """Save or update a pending post session. Delegates to SessionStore singleton."""
    return _store.save_session(chat_id, post_data, stage=stage, job_id=job_id)


def update_stage(chat_id: int, stage: str):
    """Update only the stage of an existing session."""
    return _store.update_stage(chat_id, stage)


def delete_session(chat_id: int):
    """Delete a pending post session."""
    return _store.delete_session(chat_id)


def get_style_memory(account_id: str, platform: str, limit: int = 5) -> list:
    """Get top approved posts for style injection."""
    return _store.get_style_memory(account_id, platform, limit)


def log_correction(job_id: int, account_id: str, platform: str,
                   original: str, instruction: str, revised: str):
    """Log a correction (training data)."""
    return _store.log_correction(job_id, account_id, platform, original, instruction, revised)


def log_approved(account_id: str, platform: str, format_type: str,
                 text: str, topic: str, corrections_count: int = 0) -> int:
    """Log an approved content entry (style memory). Returns new row id."""
    return _store.log_approved(account_id, platform, format_type, text, topic, corrections_count)


def check_repetition(account_id: str, topic: str, days: int = 7) -> bool:
    """Check if this topic was recently used for this account."""
    return _store.check_repetition(account_id, topic, days)
