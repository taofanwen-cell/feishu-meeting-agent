import asyncio
import json
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.settings import Settings
from app.models.feishu import MessageCallbackEvent


DOC_URL_PATTERN = re.compile(
    r"(https?://[^\s\])>]+?/(?P<kind>docx|wiki)/(?P<token>[A-Za-z0-9]+)[^\s\])>]*)",
    re.IGNORECASE,
)
LEGACY_DOC_URL_PATTERN = re.compile(
    r"https?://[^\s\])>]+?/docs/(?P<token>[A-Za-z0-9]+)[^\s\])>]*",
    re.IGNORECASE,
)
MENTION_PLACEHOLDER_PATTERN = re.compile(r"@_user_\d+")


@dataclass(frozen=True, slots=True)
class FeishuDocumentReference:
    """飞书文档链接解析结果。"""

    url: str
    kind: str
    token: str


@dataclass(frozen=True, slots=True)
class FeishuMessageSnapshot:
    """飞书消息查询结果。"""

    message_id: str
    message_type: str
    content: str
    mentions: list[dict[str, Any]]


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

    async def get_message_snapshot(self, message_id: str) -> FeishuMessageSnapshot:
        """根据 message_id 获取消息详情。"""

        response_data = await self._get(f"/open-apis/im/v1/messages/{message_id}")
        items = response_data.get("data", {}).get("items", [])
        if not items:
            raise RuntimeError("飞书没有返回消息详情。")

        item = items[0]
        body = item.get("body", {})
        return FeishuMessageSnapshot(
            message_id=item.get("message_id", message_id),
            message_type=item.get("msg_type", ""),
            content=body.get("content", "") or "",
            mentions=item.get("mentions", []) or [],
        )

    async def get_document_snapshot(
        self,
        reference: FeishuDocumentReference,
    ) -> tuple[str, str]:
        """获取文档标题和纯文本正文。"""

        document_id = await self._resolve_docx_document_id(reference)
        document = await self._get(f"/open-apis/docx/v1/documents/{document_id}")
        raw_content = await self._get(
            f"/open-apis/docx/v1/documents/{document_id}/raw_content"
        )

        title = (
            document.get("data", {})
            .get("document", {})
            .get("title", "")
            .strip()
        )
        content = (raw_content.get("data", {}).get("content") or "").strip()

        if not title:
            title = "未命名飞书文档"
        if not content:
            raise RuntimeError("飞书文档正文为空，暂时无法总结。")

        return title, content

    async def _resolve_docx_document_id(
        self,
        reference: FeishuDocumentReference,
    ) -> str:
        """把文档链接解析成 docx 文档 ID。"""

        if reference.kind == "docx":
            return reference.token

        wiki_node = await self._get(
            "/open-apis/wiki/v2/spaces/get_node",
            params={"token": reference.token},
        )
        node = wiki_node.get("data", {}).get("node", {})
        obj_type = node.get("obj_type")
        obj_token = node.get("obj_token")

        if obj_type != "docx" or not obj_token:
            raise RuntimeError(
                "当前只支持新版 docx 文档，暂不支持其他知识库节点类型。"
            )

        return obj_token

    async def _get(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """发送带应用身份鉴权的 GET 请求。"""

        tenant_access_token = await self.get_tenant_access_token()
        response = await self._client.get(
            path,
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            params=params,
        )
        response.raise_for_status()

        response_data = response.json()
        if response_data.get("code") != 0:
            raise RuntimeError(
                f"飞书接口调用失败：{response_data.get('msg', 'unknown error')}"
            )

        return response_data


def extract_user_text(event: MessageCallbackEvent) -> str:
    """提取消息中的可读文本，并移除机器人提及占位符。"""

    return extract_message_text(
        event.event.message.message_type,
        event.event.message.content,
        event.event.message.mentions,
    )


def extract_message_text(
    message_type: str,
    content: str,
    mentions: list[Any] | None = None,
) -> str:
    """从飞书消息体中提取可读文本。"""

    raw_text = _extract_message_text_without_cleanup(message_type, content)
    if not raw_text:
        return ""

    normalized_text = raw_text
    for mention in mentions or []:
        mentioned_type = getattr(mention, "mentioned_type", None)
        key = getattr(mention, "key", None)
        if mentioned_type == "bot" and key:
            normalized_text = normalized_text.replace(key, " ")

    normalized_text = MENTION_PLACEHOLDER_PATTERN.sub(" ", normalized_text)
    return " ".join(normalized_text.split())


def _extract_message_text_without_cleanup(message_type: str, content: str) -> str:
    """提取消息体原始文本，不做 @ 清理。"""

    if not content:
        return ""

    payload = json.loads(content)
    if message_type == "text":
        return str(payload.get("text", ""))

    if message_type in {"post", "interactive"}:
        return _flatten_rich_payload(payload)

    return ""


def _flatten_rich_payload(payload: Any) -> str:
    """把富文本或卡片 JSON 压平成文本。"""

    lines = _flatten_lines(payload)
    return "\n".join(line for line in lines if line.strip())


def _flatten_lines(payload: Any) -> list[str]:
    """尽量按行保留富文本结构。"""

    if isinstance(payload, list):
        lines: list[str] = []
        for item in payload:
            item_lines = _flatten_lines(item)
            if item_lines:
                lines.extend(item_lines)
        return lines

    if isinstance(payload, dict):
        if "content" in payload and isinstance(payload["content"], list):
            lines = _flatten_lines(payload["content"])
            title = str(payload.get("title", "")).strip()
            if title:
                return [title, *lines]
            return lines

        tag = payload.get("tag")
        if tag == "text":
            text = str(payload.get("text", "")).strip()
            return [text] if text else []
        if tag == "a":
            href = str(payload.get("href", "")).strip()
            text = str(payload.get("text", "")).strip()
            if href and text:
                return [f"[{text}]({href})"]
            if href:
                return [href]
            return [text] if text else []
        if tag == "at":
            placeholder = str(payload.get("user_id", "")).strip()
            return [placeholder] if placeholder else []

        if "elements" in payload and isinstance(payload["elements"], list):
            return _flatten_lines(payload["elements"])

        text = str(payload.get("text", "")).strip()
        lines: list[str] = [text] if text else []
        for key in ("fields", "options", "value"):
            value = payload.get(key)
            if isinstance(value, (list, dict)):
                lines.extend(_flatten_lines(value))
        return lines

    text = str(payload).strip()
    return [text] if text else []


def extract_feishu_document_reference(
    text: str,
) -> FeishuDocumentReference | None:
    """从文本里提取支持的飞书文档链接。"""

    match = DOC_URL_PATTERN.search(text)
    if not match:
        return None

    return FeishuDocumentReference(
        url=match.group(1),
        kind=match.group("kind").lower(),
        token=match.group("token"),
    )


def contains_legacy_feishu_doc_url(text: str) -> bool:
    """判断是否包含当前版本不支持的旧版文档链接。"""

    return bool(LEGACY_DOC_URL_PATTERN.search(text))
