from datetime import datetime, timezone
from typing import Any, Iterable

from app.core.settings import Settings
from app.services.redis_service import RedisService


class StateManager:
    """封装会话、意图、历史消息和 Agent 中间结果。"""

    def __init__(self, settings: Settings, redis_service: RedisService) -> None:
        self._settings = settings
        self._redis_service = redis_service

    async def get_session(self, user_id: str) -> dict[str, Any]:
        """读取用户会话。"""

        return await self._redis_service.get_json(self._session_key(user_id)) or {}

    async def set_session(self, user_id: str, payload: dict[str, Any]) -> None:
        """写入用户会话。"""

        await self._redis_service.set_json(
            self._session_key(user_id),
            {
                **payload,
                "updated_at": self._now_iso(),
            },
            ttl_seconds=self._settings.redis_session_ttl_seconds,
        )

    async def get_intent(self, user_id: str) -> str | None:
        """读取当前意图。"""

        return await self._redis_service.get_text(self._intent_key(user_id))

    async def set_intent(self, user_id: str, intent: str) -> None:
        """写入当前意图。"""

        await self._redis_service.set_text(
            self._intent_key(user_id),
            intent,
            ttl_seconds=self._settings.redis_session_ttl_seconds,
        )

    async def append_history(
        self,
        user_id: str,
        *,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """追加一条历史消息。"""

        await self._redis_service.push_history(
            self._history_key(user_id),
            {
                "role": role,
                "content": content,
                "metadata": metadata or {},
                "created_at": self._now_iso(),
            },
            limit=self._settings.orchestrator_history_limit,
            ttl_seconds=self._settings.redis_history_ttl_seconds,
        )

    async def get_history(self, user_id: str, *, limit: int) -> list[dict[str, Any]]:
        """读取最近若干条历史消息。"""

        return await self._redis_service.get_history(self._history_key(user_id), limit=limit)

    async def set_agent_result(
        self,
        user_id: str,
        agent_name: str,
        payload: dict[str, Any],
    ) -> None:
        """写入某个 Agent 的最近结果。"""

        await self._redis_service.set_json(
            self._result_key(user_id, agent_name),
            {
                **payload,
                "agent_name": agent_name,
                "updated_at": self._now_iso(),
            },
            ttl_seconds=self._settings.redis_result_ttl_seconds,
        )

    async def get_agent_result(self, user_id: str, agent_name: str) -> dict[str, Any] | None:
        """读取单个 Agent 的最近结果。"""

        return await self._redis_service.get_json(self._result_key(user_id, agent_name))

    async def get_agent_results(
        self,
        user_id: str,
        *,
        agent_names: Iterable[str],
    ) -> dict[str, dict[str, Any]]:
        """批量读取多个 Agent 的最近结果。"""

        results: dict[str, dict[str, Any]] = {}
        for agent_name in agent_names:
            payload = await self.get_agent_result(user_id, agent_name)
            if payload:
                results[agent_name] = payload
        return results

    def _session_key(self, user_id: str) -> str:
        return f"user:{user_id}:session"

    def _intent_key(self, user_id: str) -> str:
        return f"user:{user_id}:intent"

    def _history_key(self, user_id: str) -> str:
        return f"user:{user_id}:history"

    def _result_key(self, user_id: str, agent_name: str) -> str:
        return f"user:{user_id}:result:{agent_name}"

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat()
