from __future__ import annotations

import hashlib
import json
import os
from typing import Any

import redis


class RedisTranslationCache:
    """Store and retrieve successful translation results in Redis."""

    def __init__(
        self,
        url: str | None = None,
        ttl_seconds: int | None = None,
    ) -> None:
        redis_url = url or os.getenv("REDIS_URL", "")

        if not redis_url:
            raise RuntimeError(
                "REDIS_URL is not configured."
            )

        if ttl_seconds is None:
            ttl_seconds = int(
                os.getenv(
                    "REDIS_CACHE_TTL_SECONDS",
                    "2592000",
                )
            )

        if ttl_seconds <= 0:
            raise ValueError(
                "Redis cache TTL must be greater than zero."
            )

        self.ttl_seconds = ttl_seconds

        self.client = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
        )

        # Fail early if Redis is configured but unavailable.
        try:
            self.client.ping()
        except Exception as exc:
            raise RuntimeError(
                "Cannot connect to Redis. Check REDIS_URL "
                "and make sure Redis is running."
            ) from exc

    @staticmethod
    def make_key(
        source_text: str,
        source_language: str,
        target_language: str,
        model_id: str,
        prompt_text: str,
    ) -> str:
        """Create a key from all inputs affecting the translation."""

        prompt_hash = hashlib.sha256(
            prompt_text.encode("utf-8")
        ).hexdigest()

        cache_content = "\0".join([
            source_text,
            source_language,
            target_language,
            model_id,
            prompt_hash,
        ])

        content_hash = hashlib.sha256(
            cache_content.encode("utf-8")
        ).hexdigest()

        return f"llm:translation:{content_hash}"

    def get(self, key: str) -> dict[str, Any] | None:
        """Return a cached result, if present."""

        cached_value = self.client.get(key)

        if cached_value is None:
            return None

        try:
            result = json.loads(cached_value)
        except json.JSONDecodeError:
            self.client.delete(key)
            return None

        if not isinstance(result, dict):
            self.client.delete(key)
            return None

        return result

    def set(
        self,
        key: str,
        value: dict[str, Any],
    ) -> None:
        """Save a result with a time-to-live expiry."""

        self.client.setex(
            key,
            self.ttl_seconds,
            json.dumps(
                value,
                ensure_ascii=False,
            ),
        )