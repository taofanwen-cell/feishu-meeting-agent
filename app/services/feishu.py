import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

import httpx

from app.core.settings import Settings
from app.models.feishu import MessageCallbackEvent


logger = logging.getLogger(__name__)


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


@dataclass(frozen=True, slots=True)
class FeishuMessageFileResource:
    """飞书消息里的文件资源。"""

    file_key: str
    file_name: str


@dataclass(frozen=True, slots=True)
class FeishuCalendar:
    """机器人或用户当前可访问的日历。"""

    calendar_id: str
    summary: str
    calendar_type: str


@dataclass(frozen=True, slots=True)
class FeishuEventTime:
    """飞书日程时间结构。"""

    timestamp: int | None
    date: str | None
    timezone_name: str | None

    def to_datetime(self, target_tz: tzinfo) -> datetime | None:
        """把秒级时间戳转成指定时区时间。"""

        if self.timestamp is None:
            return None
        return datetime.fromtimestamp(self.timestamp, target_tz)


@dataclass(frozen=True, slots=True)
class FeishuCalendarEvent:
    """飞书日程事件。"""

    calendar_id: str
    event_id: str
    summary: str
    description: str
    start_time: FeishuEventTime
    end_time: FeishuEventTime
    is_all_day: bool
    status: str
    location: str


@dataclass(frozen=True, slots=True)
class FeishuUserTokenBundle:
    """用户授权换回来的 token 数据。"""

    access_token: str
    refresh_token: str | None
    expires_in: int
    refresh_token_expires_in: int | None
    scope: str
    token_type: str


@dataclass(frozen=True, slots=True)
class FeishuUserProfile:
    """使用 user_access_token 获取到的用户身份信息。"""

    open_id: str | None
    user_id: str | None
    union_id: str | None
    name: str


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

            payload = response.json()
            if payload.get("code") != 0:
                raise RuntimeError(
                    f"获取 tenant_access_token 失败：{payload.get('msg', 'unknown error')}"
                )

            self._tenant_access_token = str(payload["tenant_access_token"])
            self._tenant_access_token_expire_at = time.time() + int(payload["expire"]) - 300
            return self._tenant_access_token

    async def reply_text(self, message_id: str, text: str) -> None:
        """回复飞书消息。"""

        tenant_access_token = await self.get_tenant_access_token()
        request_payload = {
            "content": json.dumps({"text": text}, ensure_ascii=False),
            "msg_type": "text",
            "reply_in_thread": self._settings.feishu_reply_in_thread,
            "uuid": uuid.uuid4().hex,
        }
        response = await self._client.post(
            f"/open-apis/im/v1/messages/{message_id}/reply",
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            json=request_payload,
        )
        if response.is_error:
            logger.error(
                "飞书回复接口 HTTP 失败: message_id=%s status=%s text_length=%s preview=%s body=%s",
                message_id,
                response.status_code,
                len(text),
                text[:200],
                response.text,
            )
        response.raise_for_status()

        payload = response.json()
        if payload.get("code") != 0:
            logger.error(
                "飞书回复接口业务失败: message_id=%s response=%s",
                message_id,
                payload,
            )
            raise RuntimeError(f"回复飞书消息失败：{payload.get('msg', 'unknown error')}")

    async def get_message_snapshot(self, message_id: str) -> FeishuMessageSnapshot:
        """根据 message_id 获取消息详情。"""

        payload = await self._get(f"/open-apis/im/v1/messages/{message_id}")
        items = payload.get("data", {}).get("items", [])
        if not items:
            raise RuntimeError("飞书没有返回消息详情。")

        item = items[0]
        body = item.get("body", {})
        return FeishuMessageSnapshot(
            message_id=str(item.get("message_id") or message_id),
            message_type=str(item.get("msg_type") or ""),
            content=str(body.get("content") or ""),
            mentions=item.get("mentions", []) or [],
        )

    async def download_message_file(
        self,
        *,
        message_id: str,
        file_key: str,
    ) -> bytes:
        """下载飞书消息里的文件资源。"""

        tenant_access_token = await self.get_tenant_access_token()
        response = await self._client.get(
            f"/open-apis/im/v1/messages/{message_id}/resources/{file_key}",
            headers={"Authorization": f"Bearer {tenant_access_token}"},
            params={"type": "file"},
        )
        if response.is_error:
            logger.error(
                "飞书消息文件下载失败: message_id=%s file_key=%s status=%s body=%s",
                message_id,
                file_key,
                response.status_code,
                response.text,
            )
        response.raise_for_status()
        return response.content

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

    async def list_accessible_calendars(self) -> list[FeishuCalendar]:
        """列出机器人身份可访问的日历。"""

        payload = await self._get("/open-apis/calendar/v4/calendars")
        return _parse_calendar_list(payload.get("data", {}).get("calendar_list", []))

    async def get_target_calendar(self) -> FeishuCalendar:
        """返回当前项目用于查询日程的目标日历。"""

        calendars = await self.list_accessible_calendars()
        if not calendars:
            raise RuntimeError("机器人当前没有可访问的飞书日历。")

        if self._settings.feishu_calendar_default_id:
            for calendar in calendars:
                if calendar.calendar_id == self._settings.feishu_calendar_default_id:
                    return calendar

            raise RuntimeError(
                "FEISHU_CALENDAR_DEFAULT_ID 不在机器人当前可访问的日历列表里。"
            )

        for calendar in calendars:
            if calendar.calendar_type == "primary":
                return calendar

        return calendars[0]

    async def list_calendar_events(
        self,
        *,
        calendar_id: str,
        start_time: int,
        end_time: int,
    ) -> list[FeishuCalendarEvent]:
        """查询机器人身份下指定时间范围内的事件。"""

        tenant_access_token = await self.get_tenant_access_token()
        return await self._list_calendar_events_with_token(
            access_token=tenant_access_token,
            calendar_id=calendar_id,
            start_time=start_time,
            end_time=end_time,
        )

    async def exchange_code_for_user_access_token(
        self,
        *,
        code: str,
        redirect_uri: str,
    ) -> FeishuUserTokenBundle:
        """用 OAuth code 换取 user_access_token。"""

        response = await self._client.post(
            "/open-apis/authen/v2/oauth/token",
            json={
                "grant_type": "authorization_code",
                "client_id": self._settings.feishu_app_id,
                "client_secret": self._settings.feishu_app_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        response.raise_for_status()

        payload = _unwrap_response_json(response.json())
        access_token = str(payload.get("access_token") or "").strip()
        if not access_token:
            raise RuntimeError("飞书没有返回 user_access_token。")

        return FeishuUserTokenBundle(
            access_token=access_token,
            refresh_token=_none_if_empty(payload.get("refresh_token")),
            expires_in=int(payload.get("expires_in") or 0),
            refresh_token_expires_in=_coerce_int(payload.get("refresh_token_expires_in")),
            scope=str(payload.get("scope") or "").strip(),
            token_type=str(payload.get("token_type") or "Bearer").strip(),
        )

    async def refresh_user_access_token(
        self,
        *,
        refresh_token: str,
    ) -> FeishuUserTokenBundle:
        """使用 refresh_token 刷新 user_access_token。"""

        response = await self._client.post(
            "/open-apis/authen/v2/oauth/token",
            json={
                "grant_type": "refresh_token",
                "client_id": self._settings.feishu_app_id,
                "client_secret": self._settings.feishu_app_secret,
                "refresh_token": refresh_token,
            },
        )
        response.raise_for_status()

        payload = _unwrap_response_json(response.json())
        access_token = str(payload.get("access_token") or "").strip()
        if not access_token:
            raise RuntimeError("飞书刷新后没有返回新的 user_access_token。")

        return FeishuUserTokenBundle(
            access_token=access_token,
            refresh_token=_none_if_empty(payload.get("refresh_token")) or refresh_token,
            expires_in=int(payload.get("expires_in") or 0),
            refresh_token_expires_in=_coerce_int(payload.get("refresh_token_expires_in")),
            scope=str(payload.get("scope") or "").strip(),
            token_type=str(payload.get("token_type") or "Bearer").strip(),
        )

    async def get_user_profile(self, user_access_token: str) -> FeishuUserProfile:
        """使用 user_access_token 获取当前授权用户身份。"""

        response = await self._client.get(
            "/open-apis/authen/v1/user_info",
            headers={"Authorization": f"Bearer {user_access_token}"},
        )
        response.raise_for_status()

        payload = _unwrap_response_json(response.json())
        return FeishuUserProfile(
            open_id=_none_if_empty(payload.get("open_id")),
            user_id=_none_if_empty(payload.get("user_id")),
            union_id=_none_if_empty(payload.get("union_id")),
            name=str(payload.get("name") or "未命名用户").strip(),
        )

    async def get_user_target_calendar(self, user_access_token: str) -> FeishuCalendar:
        """返回当前授权用户用于查询日程的目标日历。"""

        calendars = await self.list_user_calendars(user_access_token)
        if not calendars:
            raise RuntimeError("当前授权用户没有可访问的飞书日历。")

        if self._settings.feishu_calendar_default_id:
            for calendar in calendars:
                if calendar.calendar_id == self._settings.feishu_calendar_default_id:
                    return calendar

        for calendar in calendars:
            if calendar.calendar_type == "primary":
                return calendar

        return calendars[0]

    async def list_user_calendars(self, user_access_token: str) -> list[FeishuCalendar]:
        """列出当前授权用户可访问的日历。"""

        payload = await self._get_with_bearer(
            "/open-apis/calendar/v4/calendars",
            access_token=user_access_token,
        )
        return _parse_calendar_list(payload.get("data", {}).get("calendar_list", []))

    async def list_user_calendar_events(
        self,
        *,
        user_access_token: str,
        calendar_id: str,
        start_time: int,
        end_time: int,
    ) -> list[FeishuCalendarEvent]:
        """查询用户身份下指定时间范围内的事件。"""

        return await self._list_calendar_events_with_token(
            access_token=user_access_token,
            calendar_id=calendar_id,
            start_time=start_time,
            end_time=end_time,
        )

    async def create_user_calendar_event(
        self,
        *,
        user_access_token: str,
        calendar_id: str,
        summary: str,
        description: str,
        start_time: int,
        end_time: int,
        timezone_name: str,
        idempotency_key: str,
    ) -> FeishuCalendarEvent:
        """使用用户身份在指定日历里创建事件。"""

        payload = await self._post_with_bearer(
            f"/open-apis/calendar/v4/calendars/{calendar_id}/events",
            access_token=user_access_token,
            json_body={
                "summary": summary,
                "description": description,
                "start_time": {
                    "timestamp": str(start_time),
                    "timezone": timezone_name,
                },
                "end_time": {
                    "timestamp": str(end_time),
                    "timezone": timezone_name,
                },
                "idempotency_key": idempotency_key,
            },
        )
        data = payload.get("data", {})
        event_item = _extract_created_calendar_event_item(data)
        if event_item is None:
            return _build_fallback_calendar_event(
                calendar_id=calendar_id,
                summary=summary,
                description=description,
                start_time=start_time,
                end_time=end_time,
                timezone_name=timezone_name,
                event_id=idempotency_key,
            )

        return _parse_calendar_event(calendar_id, event_item)

    async def _list_calendar_events_with_token(
        self,
        *,
        access_token: str,
        calendar_id: str,
        start_time: int,
        end_time: int,
    ) -> list[FeishuCalendarEvent]:
        """使用指定身份 token 查询事件列表。"""

        events: list[FeishuCalendarEvent] = []
        page_token = ""

        while True:
            params = {
                "start_time": str(start_time),
                "end_time": str(end_time),
                "page_size": "50",
            }
            if page_token:
                params["page_token"] = page_token

            payload = await self._get_with_bearer(
                f"/open-apis/calendar/v4/calendars/{calendar_id}/events",
                access_token=access_token,
                params=params,
            )
            data = payload.get("data", {})
            for item in data.get("items", []):
                events.append(_parse_calendar_event(calendar_id, item))

            if not data.get("has_more"):
                break

            page_token = str(data.get("page_token") or "").strip()
            if not page_token:
                break

        return sorted(events, key=_calendar_event_sort_key)

    async def _resolve_docx_document_id(self, reference: FeishuDocumentReference) -> str:
        """把文档链接解析成 docx 文档 ID。"""

        if reference.kind == "docx":
            return reference.token

        payload = await self._get(
            "/open-apis/wiki/v2/spaces/get_node",
            params={"token": reference.token},
        )
        node = payload.get("data", {}).get("node", {})
        obj_type = node.get("obj_type")
        obj_token = node.get("obj_token")
        if obj_type != "docx" or not obj_token:
            raise RuntimeError(
                f"当前只支持新版本 docx 文档，暂不支持当前知识库节点类型：{obj_type or 'unknown'}。"
            )
        return str(obj_token)

    async def _get(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """发送带应用身份鉴权的 GET 请求。"""

        tenant_access_token = await self.get_tenant_access_token()
        return await self._get_with_bearer(path, access_token=tenant_access_token, params=params)

    async def _get_with_bearer(
        self,
        path: str,
        *,
        access_token: str,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """发送带 Bearer token 的 GET 请求。"""

        response = await self._client.get(
            path,
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
        )
        response.raise_for_status()
        return _validate_openapi_response(response.json())

    async def _post_with_bearer(
        self,
        path: str,
        *,
        access_token: str,
        json_body: dict[str, Any],
    ) -> dict[str, Any]:
        """发送带 Bearer token 的 POST 请求。"""

        response = await self._client.post(
            path,
            headers={"Authorization": f"Bearer {access_token}"},
            json=json_body,
        )
        if response.is_error:
            logger.error(
                "飞书 POST 接口 HTTP 失败: path=%s status=%s request=%s body=%s",
                path,
                response.status_code,
                json_body,
                response.text,
            )
        response.raise_for_status()
        return _validate_openapi_response(response.json())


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
    if message_type == "file":
        return _extract_file_name_from_payload(payload)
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
            lines.extend(_flatten_lines(item))
        return lines

    if isinstance(payload, dict):
        file_name = _extract_file_name_from_payload(payload)
        if file_name:
            return [file_name]

        if "content" in payload and isinstance(payload["content"], list):
            lines = _flatten_lines(payload["content"])
            title = str(payload.get("title", "")).strip()
            return [title, *lines] if title else lines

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
        lines = [text] if text else []
        for key in ("fields", "options", "value"):
            value = payload.get(key)
            if isinstance(value, (list, dict)):
                lines.extend(_flatten_lines(value))
        return lines

    text = str(payload).strip()
    return [text] if text else []


def extract_feishu_document_reference(text: str) -> FeishuDocumentReference | None:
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


def extract_message_file_resource(
    message_type: str,
    content: str,
) -> FeishuMessageFileResource | None:
    """从飞书消息体中提取文件资源。"""

    if not content:
        return None

    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return None

    if message_type == "file":
        return _build_file_resource_from_payload(payload)
    return _find_file_resource(payload)


def _extract_file_name_from_payload(payload: Any) -> str:
    """尽量从消息 payload 里提取文件名。"""

    if not isinstance(payload, dict):
        return ""

    for key in ("file_name", "name", "title"):
        value = str(payload.get(key) or "").strip()
        if value and "." in value:
            return value
    return ""


def _build_file_resource_from_payload(payload: Any) -> FeishuMessageFileResource | None:
    """把单个 payload 转成文件资源对象。"""

    if not isinstance(payload, dict):
        return None

    file_key = str(payload.get("file_key") or "").strip()
    file_name = _extract_file_name_from_payload(payload)
    if not file_key or not file_name:
        return None

    return FeishuMessageFileResource(
        file_key=file_key,
        file_name=file_name,
    )


def _find_file_resource(payload: Any) -> FeishuMessageFileResource | None:
    """递归搜索嵌套消息体里的文件资源。"""

    direct = _build_file_resource_from_payload(payload)
    if direct is not None:
        return direct

    if isinstance(payload, dict):
        for value in payload.values():
            result = _find_file_resource(value)
            if result is not None:
                return result
        return None

    if isinstance(payload, list):
        for item in payload:
            result = _find_file_resource(item)
            if result is not None:
                return result

    return None


def _parse_calendar_list(items: list[dict[str, Any]]) -> list[FeishuCalendar]:
    """把飞书日历列表转换成内部结构。"""

    calendars: list[FeishuCalendar] = []
    for item in items:
        calendar_id = str(item.get("calendar_id") or "").strip()
        if not calendar_id:
            continue
        calendars.append(
            FeishuCalendar(
                calendar_id=calendar_id,
                summary=str(item.get("summary") or "").strip() or calendar_id,
                calendar_type=str(item.get("type") or "").strip(),
            )
        )
    return calendars


def _parse_calendar_event(calendar_id: str, item: dict[str, Any]) -> FeishuCalendarEvent:
    """把飞书事件转换成内部结构。"""

    summary = str(item.get("summary") or "").strip() or "未命名会议"
    description = str(item.get("description") or "").strip()
    status = str(item.get("status") or "").strip()
    location = _extract_location_name(item.get("location"))

    return FeishuCalendarEvent(
        calendar_id=calendar_id,
        event_id=str(item.get("event_id") or "").strip(),
        summary=summary,
        description=description,
        start_time=_parse_event_time(item.get("start_time")),
        end_time=_parse_event_time(item.get("end_time")),
        is_all_day=bool(item.get("is_all_day", False)),
        status=status,
        location=location,
    )


def _extract_created_calendar_event_item(data: dict[str, Any]) -> dict[str, Any] | None:
    """从创建事件接口返回里尽量提取事件对象。"""

    for key in ("event", "calendar_event", "calendarEvent"):
        value = data.get(key)
        if isinstance(value, dict):
            return value

    items = data.get("items")
    if isinstance(items, list) and items and isinstance(items[0], dict):
        return items[0]

    if isinstance(data, dict) and any(
        key in data for key in ("event_id", "summary", "start_time", "end_time")
    ):
        return data

    return None


def _build_fallback_calendar_event(
    *,
    calendar_id: str,
    summary: str,
    description: str,
    start_time: int,
    end_time: int,
    timezone_name: str,
    event_id: str,
) -> FeishuCalendarEvent:
    """当飞书返回体缺少事件详情时，用请求参数回填一个事件对象。"""

    return FeishuCalendarEvent(
        calendar_id=calendar_id,
        event_id=event_id,
        summary=summary,
        description=description,
        start_time=FeishuEventTime(
            timestamp=start_time,
            date=None,
            timezone_name=timezone_name,
        ),
        end_time=FeishuEventTime(
            timestamp=end_time,
            date=None,
            timezone_name=timezone_name,
        ),
        is_all_day=False,
        status="confirmed",
        location="",
    )


def _parse_event_time(payload: Any) -> FeishuEventTime:
    """解析飞书事件中的时间字段。"""

    if isinstance(payload, dict):
        return FeishuEventTime(
            timestamp=_coerce_int(payload.get("timestamp")),
            date=_none_if_empty(payload.get("date")),
            timezone_name=_none_if_empty(payload.get("timezone")),
        )

    return FeishuEventTime(
        timestamp=_coerce_int(payload),
        date=None,
        timezone_name=None,
    )


def _extract_location_name(payload: Any) -> str:
    """从 location 字段中提取地点。"""

    if isinstance(payload, dict):
        for key in ("name", "address", "display_name"):
            value = str(payload.get(key) or "").strip()
            if value:
                return value
        return ""
    return str(payload or "").strip()


def _calendar_event_sort_key(event: FeishuCalendarEvent) -> tuple[int, int | str, str]:
    """给日程排序，优先按开始时间。"""

    if event.start_time.timestamp is not None:
        return (0, event.start_time.timestamp, event.summary)
    if event.start_time.date:
        return (1, event.start_time.date, event.summary)
    return (2, event.summary, event.event_id)


def _unwrap_response_json(payload: dict[str, Any]) -> dict[str, Any]:
    """兼容飞书标准返回包装和 OAuth 风格直接返回。"""

    if "code" in payload:
        if payload.get("code") != 0:
            raise RuntimeError(f"飞书接口调用失败：{payload.get('msg', 'unknown error')}")
        data = payload.get("data")
        return data if isinstance(data, dict) else payload
    return payload


def _validate_openapi_response(payload: dict[str, Any]) -> dict[str, Any]:
    """校验标准 open-apis 返回，但保留原始包装结构。"""

    if payload.get("code") != 0:
        raise RuntimeError(f"飞书接口调用失败：{payload.get('msg', 'unknown error')}")
    return payload


def _coerce_int(value: Any) -> int | None:
    """把飞书返回值安全转成整数。"""

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _none_if_empty(value: Any) -> str | None:
    """空字符串转成 None。"""

    text = str(value or "").strip()
    return text or None
