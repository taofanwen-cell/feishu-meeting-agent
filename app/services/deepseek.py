import json
from typing import Any

import httpx

from app.core.settings import Settings


class DeepSeekService:
    """负责调用 DeepSeek 聊天补全接口。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.deepseek_base_url,
            timeout=settings.http_timeout_seconds,
            headers={
                "Authorization": f"Bearer {settings.deepseek_api_key}",
                "Content-Type": "application/json",
            },
        )

    async def close(self) -> None:
        """关闭底层 HTTP 连接。"""

        await self._client.aclose()

    async def chat(self, messages: list[dict[str, str]]) -> str:
        """发送任意消息列表给 DeepSeek。"""

        payload = {
            "model": self._settings.deepseek_model,
            "messages": messages,
            "stream": False,
        }

        response = await self._client.post("/chat/completions", json=payload)
        response.raise_for_status()

        response_data = response.json()
        choices = response_data.get("choices", [])
        if not choices:
            raise RuntimeError("DeepSeek 没有返回候选结果。")

        message = choices[0].get("message", {})
        content = (message.get("content") or "").strip()
        if not content:
            raise RuntimeError("DeepSeek 返回内容为空。")

        return content

    async def chat_json(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        """让 DeepSeek 返回 JSON，并解析成对象。"""

        text = await self.chat(messages)
        return self._extract_json_object(text)

    async def generate_reply(
        self,
        *,
        user_text: str,
        history: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
        context_blocks: list[str] | None = None,
    ) -> str:
        """生成普通聊天回复。"""

        messages = [
            {
                "role": "system",
                "content": system_prompt or self._settings.deepseek_system_prompt,
            }
        ]

        if context_blocks:
            messages.append(
                {
                    "role": "system",
                    "content": "额外上下文如下，请只在有帮助时使用：\n\n" + "\n\n".join(context_blocks),
                }
            )

        messages.extend(self._history_to_messages(history or []))
        messages.append({"role": "user", "content": user_text})
        return await self.chat(messages)

    async def generate_json(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        """通用 JSON 生成入口。"""

        return await self.chat_json(messages)

    def _history_to_messages(self, history: list[dict[str, Any]]) -> list[dict[str, str]]:
        """把 Redis 里的历史记录转成聊天消息。"""

        messages: list[dict[str, str]] = []
        for item in history:
            role = str(item.get("role") or "").strip()
            content = str(item.get("content") or "").strip()
            if role not in {"user", "assistant"} or not content:
                continue
            messages.append({"role": role, "content": content})
        return messages

    def _extract_json_object(self, text: str) -> dict[str, Any]:
        """从模型输出中截取第一个 JSON 对象。"""

        cleaned = text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()

        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end < 0 or end < start:
            raise RuntimeError(f"DeepSeek 没有返回可解析的 JSON：{text}")

        payload = json.loads(cleaned[start : end + 1])
        if not isinstance(payload, dict):
            raise RuntimeError("DeepSeek 返回的 JSON 不是对象。")
        return payload
