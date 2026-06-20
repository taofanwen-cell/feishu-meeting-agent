import asyncio
import json
import time
import uuid

import httpx

from app.core.settings import Settings
from app.models.feishu import MessageCallbackEvent


class FeishuService:
    """负责调用飞书开放平台接口。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = httpx.AsyncClient(
            base_url=settings.feishu_base_url,
            timeout=settings.http_timeout_seconds,
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        self._tenant_access_token = ""
        self._tenant_access_token_expire_at = 0.0
        self._token_lock = asyncio.Lock()

    async def close(self) -> None:
        """关闭底层 HTTP 连接。"""

        await self._client.aclose()

    def verify_callback_token(self, callback_token: str) -> bool:
        """校验回调 token 是否来自当前应用。"""

        return callback_token == self._settings.feishu_verification_token

    async def get_tenant_access_token(self) -> str:
        """获取并缓存 tenant_access_token。"""

        if self._tenant_access_token and time.time() < self._tenant_access_token_expire_at:
            return self._tenant_access_token

        async with self._token_lock:
            if self._tenant_access_token and time.time() < self._tenant_access_token_expire_at:
                return self._tenant_access_token

            response = await self._client.post(
                "/open-apis/auth/v3/tenant_access_token/internal",
                json={
                    "app_id": self._settings.feishu_app_id,
                    "app_secret": self._settings.feishu_app_secret,
                },
            )
            response.raise_for_status()

            response_data = response.json()
            if response_data.get("code") != 0:
                raise RuntimeError(
                    f"获取 tenant_access_token 失败：{response_data.get('msg', 'unknown error')}"
                )

            expire_seconds = int(response_data["expire"])
            self._tenant_access_token = response_data["tenant_access_token"]
            self._tenant_access_token_expire_at = time.time() + expire_seconds - 300
            return self._tenant_access_token

    async def reply_text(self, message_id: str, text: str) -> None:
        """回复飞书消息。"""

        tenant_access_token = await self.get_tenant_access_token()
        response = await self._client.post(
            f"/open-apis/im/v1/messages/{message_id}/reply",
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            json={
                "content": json.dumps({"text": text}, ensure_ascii=False),
                "msg_type": "text",
                "reply_in_thread": self._settings.feishu_reply_in_thread,
                "uuid": uuid.uuid4().hex,
            },
        )
        response.raise_for_status()

        response_data = response.json()
        if response_data.get("code") != 0:
            raise RuntimeError(
                f"回复飞书消息失败：{response_data.get('msg', 'unknown error')}"
            )


def extract_user_text(event: MessageCallbackEvent) -> str:
    """提取文本消息内容，并移除机器人提及占位符。"""

    if event.event.message.message_type != "text":
        return ""

    content_data = json.loads(event.event.message.content)
    text = content_data.get("text", "")

    for mention in event.event.message.mentions:
        if mention.mentioned_type == "bot":
            text = text.replace(mention.key, "")

    return " ".join(text.split())
