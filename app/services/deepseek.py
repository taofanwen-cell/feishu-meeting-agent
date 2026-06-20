import httpx

from app.core.settings import Settings


class DeepSeekService:
    """负责调用 DeepSeek 对话补全接口。"""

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

    async def generate_reply(self, user_text: str) -> str:
        """把用户文本发送给 DeepSeek，并返回文本结果。"""

        payload = {
            "model": self._settings.deepseek_model,
            "messages": [
                {
                    "role": "system",
                    "content": self._settings.deepseek_system_prompt,
                },
                {
                    "role": "user",
                    "content": user_text,
                },
            ],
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
