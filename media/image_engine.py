"""
Image generation engine using Google Imagen API.
Moved from src/image_engine.py with parallel generation and retry logic.
"""

import os
import base64
import time
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from openai import OpenAI
from config.settings import Config
from core.retry import retry_with_backoff
from ai.prompt_builder import IMAGE_STYLE_SUFFIX

logger = logging.getLogger(__name__)


class ImageEngine:
    """Generates images using OpenAI DALL-E 3."""

    def __init__(self):
        self.api_key = Config.OPENAI_API_KEY
        self.output_dir = "temp_processing"
        os.makedirs(self.output_dir, exist_ok=True)
        self.client = OpenAI(api_key=self.api_key) if self.api_key else None

    @retry_with_backoff(max_attempts=2, base_delay=3.0)
    def generate_image(self, prompt: str, index: int = 0) -> str:
        """Generate a single image using OpenAI DALL-E 3."""
        if not self.client:
            logger.error("❌ OpenAI API key missing — cannot generate images")
            raise Exception("OpenAI API key missing")

        logger.info(f"🎨 Generating DALL-E image #{index}: {prompt[:50]}...")

        try:
            response = self.client.images.generate(
                model="dall-e-3",
                prompt=prompt,
                size="1024x1024",
                quality="standard",
                n=1,
            )
            image_url = response.data[0].url
            
            # Download the image
            img_response = requests.get(image_url, timeout=30)
            if img_response.status_code == 200:
                path = os.path.join(self.output_dir, f"img_{int(time.time())}_{index}.png")
                with open(path, "wb") as f:
                    f.write(img_response.content)
                logger.info(f"✅ Image #{index} generated with DALL-E 3")
                return path
            else:
                raise Exception(f"Failed to download image: {img_response.status_code}")
                
        except Exception as e:
            logger.error(f"❌ DALL-E generation failed: {e}")
            raise

    def generate_carousel_images(self, prompts: list[str]) -> list[str]:
        """Generate images in parallel using ThreadPoolExecutor."""
        image_paths = []
        styled_prompts = [f"{p}{IMAGE_STYLE_SUFFIX}" for p in prompts]

        with ThreadPoolExecutor(max_workers=Config.MAX_WORKERS) as executor:
            futures = {
                executor.submit(self.generate_image, prompt, i): i
                for i, prompt in enumerate(styled_prompts)
            }

            results = {}
            for future in as_completed(futures):
                idx = futures[future]
                try:
                    path = future.result()
                    results[idx] = path
                except Exception as e:
                    logger.error(f"Error generating image #{idx}: {e}")

        # Return in order
        for i in range(len(prompts)):
            if i in results:
                image_paths.append(results[i])

        logger.info(f"✅ Generated {len(image_paths)}/{len(prompts)} carousel images")
        return image_paths
