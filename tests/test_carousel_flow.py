import pytest
from unittest.mock import MagicMock, patch
from core.pipeline import ContentPipeline
from database.models import init_db, get_session_factory, Job

@pytest.fixture
def db_session():
    engine = init_db()
    Session = get_session_factory()
    session = Session()
    yield session
    session.close()

@patch("ai.gemini_engine.GeminiEngine.generate_kavi_content")
@patch("media.image_engine.ImageEngine.generate_carousel_images")
@patch("media.visual_processor.VisualProcessor.process_carousel")
def test_kavi_carousel_flow(mock_visual, mock_image, mock_gemini, db_session):
    # Setup mocks
    mock_gemini.return_value = {
        "content_text": "Instagram Caption",
        "carousel_slides": ["Slide 1", "Slide 2"],
        "image_prompts": ["Prompt 1", "Prompt 2"]
    }
    mock_image.return_value = ["temp/base1.png", "temp/base2.png"]
    mock_visual.return_value = ["temp/final1.png", "temp/final2.png"]

    pipeline = ContentPipeline()
    
    # Execute
    result = pipeline.process_kavi(
        topic="Stop loss pain",
        account_id="memes",
        platform="instagram",
        format_type="carousel",
        user_id=12345
    )

    # Verify result
    assert result["content_text"] == "Instagram Caption"
    assert result["image_paths"] == ["temp/final1.png", "temp/final2.png"]
    assert "job_id" in result

    # Verify mocks called
    mock_gemini.assert_called_once()
    mock_image.assert_called_once_with(["Prompt 1", "Prompt 2"])
    mock_visual.assert_called_once_with(["temp/base1.png", "temp/base2.png"], ["Slide 1", "Slide 2"])

    # Verify DB state
    job = db_session.query(Job).filter_by(id=result["job_id"]).first()
    assert job.status == "generated"
    assert job.format_type == "carousel"
