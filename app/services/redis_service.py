import json
from typing import Any

import redis.asyncio as redis

from app.core.settings import Settings


class RedisService:
    """对 redis.asyncio 的轻量封装。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: redis.Redis | None = None

    async def connect(self) -> None:
        """建立 Redis 连接并提前校验。"""

        self._client = redis.from_url(
            self._settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
        )
        try:
            await self._client.ping()
        except Exception as exc:
            await self._client.aclose()
            self._client = None
            raise RuntimeError(
                f"无法连接 Redis：{self._settings.redis_url}。请先启动 Redis，再启动飞书 Agent。"
            ) from exc

    async def close(self) -> None:
        """关闭底层连接。"""

        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def get_json(self, key: str) -> dict[str, Any] | None:
        """读取 JSON 对象。"""

        value = await self._require_client().get(key)
        if not value:
            return None
        payload = json.loads(value)
        return payload if isinstance(payload, dict) else None

    async def set_json(
        self,
        key: str,
        value: dict[str, Any],
        *,
        ttl_seconds: int,
    ) -> None:
        """写入 JSON 对象。"""

        await self._require_client().set(
            key,
            json.dumps(value, ensure_ascii=False),
            ex=ttl_seconds,
        )

    async def get_text(self, key: str) -> str | None:
        """读取纯文本值。"""

        value = await self._require_client().get(key)
        return str(value) if value is not None else None

    async def set_text(
        self,
        key: str,
        value: str,
        *,
        ttl_seconds: int,
    ) -> None:
        """写入纯文本值。"""

        await self._require_client().set(key, value, ex=ttl_seconds)

    async def push_history(
        self,
        key: str,
        entry: dict[str, Any],
        *,
        limit: int,
        ttl_seconds: int,
    ) -> None:
        """压入一条历史消息，并裁剪到固定长度。"""

        client = self._require_client()
        async with client.pipeline(transaction=True) as pipeline:
            pipeline.lpush(key, json.dumps(entry, ensure_ascii=False))
            pipeline.ltrim(key, 0, limit - 1)
            pipeline.expire(key, ttl_seconds)
            await pipeline.execute()

    async def get_history(self, key: str, *, limit: int) -> list[dict[str, Any]]:
        """按时间顺序读取历史消息。"""

        items = await self._require_client().lrange(key, 0, max(limit - 1, 0))
        results: list[dict[str, Any]] = []
        for item in reversed(items):
            payload = json.loads(item)
            if isinstance(payload, dict):
                results.append(payload)
        return results

    def _require_client(self) -> redis.Redis:
        """确保连接已经建立。"""

        if self._client is None:
            raise RuntimeError("Redis 还没有完成初始化连接。")
        return self._client
