"""
X (Twitter) client — posts content via Twitter API v2 with OAuth 1.0a.

Requires env vars:
  X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET
"""

import logging
from config.settings import Config

logger = logging.getLogger(__name__)

TWITTER_API_BASE = "https://api.twitter.com/2"


class XClient:
    """Publish content to X (Twitter) using API v2 + OAuth 1.0a User Context."""

    def __init__(self):
        self.api_key = Config.X_API_KEY
        self.api_secret = Config.X_API_SECRET
        self.access_token = Config.X_ACCESS_TOKEN
        self.access_token_secret = Config.X_ACCESS_TOKEN_SECRET

        if not self.is_configured():
            logger.warning(
                "⚠️ X/Twitter credentials not fully set — X publishing will be unavailable. "
                "Add X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET to .env"
            )

    def is_configured(self) -> bool:
        """Return True only if all 4 OAuth 1.0a credentials are set and non-empty."""
        return all([
            self.api_key,
            self.api_secret,
            self.access_token,
            self.access_token_secret,
        ])

    def _get_oauth_session(self):
        """Create an OAuth 1.0a-authenticated requests session."""
        try:
            from requests_oauthlib import OAuth1Session
        except ImportError:
            raise ImportError(
                "requests-oauthlib is required for X publishing. "
                "Run: pip install requests-oauthlib"
            )
        return OAuth1Session(
            client_key=self.api_key,
            client_secret=self.api_secret,
            resource_owner_key=self.access_token,
            resource_owner_secret=self.access_token_secret,
        )

    def post_tweet(self, text: str) -> dict:
        """
        Post a single tweet.

        Automatically truncates to 280 characters if over limit.

        Args:
            text: Tweet text content.

        Returns:
            API response dict: {"data": {"id": "...", "text": "..."}}

        Raises:
            RuntimeError: If credentials are not configured.
            RuntimeError: On HTTP 429 rate limit.
            Exception:    On other API errors.
        """
        if not self.is_configured():
            raise RuntimeError(
                "X credentials not configured. Add X_API_KEY credentials to .env to enable."
            )

        # Truncate to 280 chars
        if len(text) > 280:
            text = text[:277] + "..."
            logger.warning("Tweet truncated to 280 characters")

        session = self._get_oauth_session()
        response = session.post(
            f"{TWITTER_API_BASE}/tweets",
            json={"text": text},
        )

        if response.status_code == 429:
            raise RuntimeError(
                "X API rate limit reached. Free tier allows 500 posts/month."
            )

        if not response.ok:
            logger.error(f"X API error {response.status_code}: {response.text}")
            response.raise_for_status()

        result = response.json()
        tweet_id = result.get("data", {}).get("id", "unknown")
        logger.info(f"✅ Tweet posted: id={tweet_id}")
        return result

    def post_thread(self, tweets: list[str]) -> list[dict]:
        """
        Post a sequence of tweets as a thread.

        First tweet: posted normally.
        Subsequent tweets: posted as replies to the previous tweet.

        Args:
            tweets: List of tweet text strings (one per tweet in the thread).

        Returns:
            List of API response dicts, one per successfully posted tweet.
            Stops if any tweet fails (does not continue the thread).
        """
        if not self.is_configured():
            raise RuntimeError(
                "X credentials not configured. Add X_API_KEY credentials to .env to enable."
            )

        if not tweets:
            return []

        results = []
        previous_id = None

        for i, tweet_text in enumerate(tweets):
            # Truncate
            if len(tweet_text) > 280:
                tweet_text = tweet_text[:277] + "..."

            payload = {"text": tweet_text}
            if previous_id:
                payload["reply"] = {"in_reply_to_tweet_id": previous_id}

            try:
                session = self._get_oauth_session()
                response = session.post(
                    f"{TWITTER_API_BASE}/tweets",
                    json=payload,
                )

                if response.status_code == 429:
                    raise RuntimeError(
                        "X API rate limit reached. Free tier allows 500 posts/month."
                    )

                if not response.ok:
                    logger.error(
                        f"X API error on tweet {i+1}/{len(tweets)}: "
                        f"{response.status_code} — {response.text}"
                    )
                    response.raise_for_status()

                result = response.json()
                tweet_id = result.get("data", {}).get("id")
                logger.info(f"✅ Thread tweet {i+1}/{len(tweets)} posted: id={tweet_id}")
                results.append(result)
                previous_id = tweet_id

            except Exception as e:
                logger.error(f"Thread stopped at tweet {i+1}: {e}")
                break

        return results
