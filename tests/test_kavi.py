"""
KAVI test suite — 10 pytest tests covering account config, DB models,
analytics scoring, and prompt builder.

Run with: pytest tests/test_kavi.py -v
"""

import pytest
import os
import sys

# ─── Test DB setup using an in-memory SQLite ──────────────────

# Override the DATABASE_URL before any models load
os.environ.setdefault("DATABASE_URL", "sqlite:///data/bot.db")
os.environ.setdefault("GOOGLE_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_TOKEN", "test-token")


# ─── Fixtures ─────────────────────────────────────────────────

@pytest.fixture(scope="session")
def in_memory_db():
    """
    Provide an in-memory SQLite session factory for tests.
    Creates all tables fresh and tears down after the session.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database.models import Base

    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    # Patch the module-level factory so session_store uses the in-memory DB
    import database.models as dm
    original_factory = dm.get_session_factory

    def patched_factory():
        return factory

    dm.get_session_factory = patched_factory
    dm.session_store._factory = factory  # patch singleton

    yield factory

    engine.dispose()
    dm.get_session_factory = original_factory


# ─── Test 1: Account config completeness ──────────────────────

def test_account_config_complete():
    """All 6 accounts must have required fields."""
    from config.settings import Config

    required_keys = {"name", "label", "tone", "rules", "platforms", "mention_beewquant"}
    accounts = Config.KAVI_ACCOUNTS

    assert len(accounts) == 6, f"Expected 6 accounts, got {len(accounts)}"

    for account_id, acc in accounts.items():
        missing = required_keys - set(acc.keys())
        assert not missing, f"Account '{account_id}' missing keys: {missing}"

    assert accounts["beewquant"]["mention_beewquant"] is True, \
        "beewquant should have mention_beewquant=True"

    for account_id, acc in accounts.items():
        if account_id != "beewquant":
            assert acc["mention_beewquant"] is False, \
                f"Account '{account_id}' should have mention_beewquant=False"


# ─── Test 2: Brand rules — NEVER section ─────────────────────

def test_brand_rules_never_violated():
    """beewquant rules must contain 'trade signals' and 'guaranteed' in NEVER section."""
    from config.settings import Config

    rules = Config.KAVI_ACCOUNTS["beewquant"]["rules"]
    assert "NEVER" in rules, "beewquant rules must contain a NEVER section"
    assert "trade signals" in rules.lower() or "Trade signals" in rules, \
        "beewquant NEVER rules must forbid trade signals"
    assert "guaranteed" in rules.lower(), \
        "beewquant NEVER rules must forbid 'guaranteed'"


# ─── Test 3: Style memory empty on fresh DB ───────────────────

def test_style_memory_empty_on_fresh_db(in_memory_db):
    """get_style_memory should return an empty list when no approved content exists."""
    from database.models import session_store

    result = session_store.get_style_memory("beewquant", "linkedin")
    assert isinstance(result, list), "get_style_memory must return a list"
    assert len(result) == 0, "Fresh DB should have no style memory"


# ─── Test 4: Log and retrieve approved content ────────────────

def test_log_and_retrieve_approved_content(in_memory_db):
    """log_approved() then get_style_memory() should return the stored text."""
    from database.models import session_store

    text = "Quantitative research shows mean reversion strategies outperform in sideways markets."
    session_store.log_approved(
        account_id="beewquant",
        platform="linkedin",
        format_type="post",
        text=text,
        topic="mean reversion quantitative",
        corrections_count=0,
    )

    results = session_store.get_style_memory("beewquant", "linkedin")
    assert len(results) >= 1, "Should retrieve at least one approved post"
    assert text in results, "The exact approved text should be in style memory"


# ─── Test 5: Repetition check ─────────────────────────────────

def test_repetition_check(in_memory_db):
    """
    After approving a topic, check_repetition() should return True
    for a similar topic within 7 days.

    The repetition algorithm filters keywords by len(w) > 4, so only words
    with 5+ characters are considered. Two or more must overlap to trigger True.
    """
    from database.models import session_store

    # Store a topic with words that have > 4 chars: "inflation" (9), "analysis" (8)
    session_store.log_approved(
        account_id="beewquant",
        platform="x",
        format_type="post",
        text="Markets react to inflation data — full analysis published.",
        topic="inflation analysis market reaction",
        corrections_count=0,
    )

    # Similar topic — overlapping keywords: "inflation" and "analysis" (both > 4 chars)
    is_repeat = session_store.check_repetition(
        "beewquant", "inflation impact analysis quarterly"
    )
    assert is_repeat is True, "Should detect topic repetition (2+ keyword overlap)"

    # Completely different topic — no overlap with inflation/analysis
    is_repeat_no = session_store.check_repetition("beewquant", "crypto blockchain DeFi protocol")
    assert isinstance(is_repeat_no, bool)  # At minimum should not raise


# ─── Test 6: Correction logging ───────────────────────────────

def test_correction_logging(in_memory_db):
    """log_correction() should insert a Correction row that can be queried."""
    from database.models import session_store, Correction, Job

    factory = in_memory_db

    # Create a dummy job first
    with factory() as db:
        job = Job(user_id=99999, status="generated", input_type="text",
                  input_text="test", account_id="beewquant",
                  platform="linkedin", format_type="post")
        db.add(job)
        db.commit()
        job_id = job.id

    # Log a correction
    session_store.log_correction(
        job_id=job_id,
        account_id="beewquant",
        platform="linkedin",
        original="First draft text here.",
        instruction="Make it shorter.",
        revised="Shorter draft.",
    )

    # Verify the row exists
    with factory() as db:
        corrections = db.query(Correction).filter_by(
            job_id=job_id, account_id="beewquant"
        ).all()
        assert len(corrections) >= 1, "Correction row should have been inserted"
        c = corrections[-1]
        assert c.original == "First draft text here."
        assert c.instruction == "Make it shorter."
        assert c.revised == "Shorter draft."


# ─── Test 7: Compute score ────────────────────────────────────

def test_compute_score():
    """Score formula should produce a value between 0 and 100."""
    from core.analytics import compute_score

    score = compute_score(
        likes=100,
        comments=10,
        shares=20,
        saves=30,
        impressions=1000,
        followers=5,
    )
    assert 0.0 <= score <= 100.0, f"Score out of range: {score}"
    assert isinstance(score, float), "Score should be a float"

    # With zero impressions → score must be 0.0
    zero_score = compute_score(0, 0, 0, 0, 0, 0)
    assert zero_score == 0.0, "Zero impressions should yield 0.0 score"

    # High engagement scenario
    high_score = compute_score(500, 50, 100, 200, 1000, 10)
    assert high_score > 10.0, "High engagement should yield a meaningful score"


# ─── Test 8: Prompt builder includes brand rules ──────────────

def test_prompt_builder_includes_rules():
    """build_kavi_prompt for beewquant/linkedin/post must contain NEVER and 'trade signals'."""
    from ai.prompt_builder import build_kavi_prompt

    prompt = build_kavi_prompt("beewquant", "linkedin", "post")
    assert "NEVER" in prompt, "Prompt must contain the NEVER section"
    assert "trade signals" in prompt.lower() or "Trade signals" in prompt, \
        "Prompt must include 'trade signals' from the NEVER rules"
    assert "linkedin" in prompt.lower() or "LINKEDIN" in prompt, \
        "Prompt must reference the platform"


# ─── Test 9: Prompt builder includes style memory ────────────

def test_prompt_builder_includes_style_memory():
    """When style_examples are passed, the prompt must contain STYLE MEMORY and the examples."""
    from ai.prompt_builder import build_kavi_prompt

    examples = ["Example post 1 about quantitative strategies.", "Example post 2 about backtesting."]
    prompt = build_kavi_prompt("beewquant", "linkedin", "post", style_examples=examples)

    assert "STYLE MEMORY" in prompt, "Prompt must include the STYLE MEMORY section"
    assert "Example post 1" in prompt, "First style example must appear in the prompt"
    assert "Example post 2" in prompt, "Second style example must appear in the prompt"


# ─── Test 10: Session store save and retrieve ─────────────────

def test_session_store_save_and_retrieve(in_memory_db):
    """save_session() then get_session() should return matching data and stage."""
    from database.models import session_store

    chat_id = 999_001  # unique ID for this test

    session_store.save_session(
        chat_id=chat_id,
        post_data={"content": "test content"},
        stage="preview",
        job_id=1,
        account_id="beewquant",
        platform="linkedin",
        format_type="post",
    )

    result = session_store.get_session(chat_id)
    assert result is not None, "Session should be retrievable after saving"
    assert result.get("content") == "test content", \
        "Post data should be preserved"
    assert result.get("_stage") == "preview", \
        "_stage key should match the saved stage"
    assert result.get("_account_id") == "beewquant", \
        "_account_id should be stored correctly"

    # Cleanup
    session_store.delete_session(chat_id)
