import html
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, time as clock_time, timedelta, timezone

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.settings import Settings, get_settings
from app.models.feishu import MessageCallbackEvent, UrlVerificationRequest
from app.services.deepseek import DeepSeekService
from app.services.feishu import (
    FeishuCalendar,
    FeishuCalendarEvent,
    FeishuDocumentReference,
    FeishuMessageSnapshot,
    FeishuService,
    contains_legacy_feishu_doc_url,
    extract_feishu_document_reference,
    extract_message_text,
    extract_user_text,
)
from app.services.user_tokens import UserTokenService


settings = get_settings()
logger = logging.getLogger(__name__)

DOCUMENT_SUMMARY_KEYWORDS = ("总结", "摘要", "概括", "提炼", "梳理")
DOCUMENT_HINT_KEYWORDS = ("文档", "飞书文档", "wiki", "docx", "知识库")
SCHEDULE_KEYWORDS = ("会议", "日程", "安排", "开会", "有会")
DATE_OFFSET_BY_TEXT = {
    "今天": 0,
    "今日": 0,
    "明天": 1,
    "后天": 2,
    "大后天": 3,
}
SCHEDULE_CONTEXT_TTL_SECONDS = 10 * 60


@dataclass(slots=True)
class ConversationContext:
    """短期会话上下文。"""

    topic: str
    updated_at: float


@dataclass(frozen=True, slots=True)
class CalendarIntent:
    """一次日历查询意图。"""

    day_offset: int | None
    needs_clarification: bool


@asynccontextmanager
async def lifespan(app: FastAPI):
    """初始化应用级服务。"""

    feishu_service = FeishuService(settings)
    app.state.settings = settings
    app.state.deepseek_service = DeepSeekService(settings)
    app.state.feishu_service = feishu_service
    app.state.user_token_service = UserTokenService(settings, feishu_service)
    app.state.conversation_contexts = {}

    try:
        yield
    finally:
        await app.state.deepseek_service.close()
        await feishu_service.close()


app = FastAPI(
    title="feishu-agent",
    version="0.5.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health() -> dict[str, str]:
    """健康检查接口。"""

    return {"status": "ok"}


@app.get("/auth/feishu/login")
async def feishu_oauth_login(
    request: Request,
    sender_open_id: str | None = Query(default=None),
    chat_id: str | None = Query(default=None),
) -> RedirectResponse:
    """先落本地，再跳飞书 OAuth 授权页。"""

    token_service: UserTokenService = request.app.state.user_token_service
    authorize_url = token_service.build_authorize_url(
        sender_open_id=sender_open_id,
        chat_id=chat_id,
    )
    return RedirectResponse(url=authorize_url, status_code=status.HTTP_302_FOUND)


@app.get("/auth/feishu/callback")
async def feishu_oauth_callback(
    request: Request,
    code: str | None = Query(default=None),
    state_value: str | None = Query(default=None, alias="state"),
    error: str | None = Query(default=None),
    error_description: str | None = Query(default=None),
) -> HTMLResponse:
    """处理飞书 OAuth 回调。"""

    if error:
        return HTMLResponse(
            build_oauth_result_page(
                title="授权失败",
                description=error_description or error,
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    if not code:
        return HTMLResponse(
            build_oauth_result_page(
                title="授权失败",
                description="飞书回调里没有带授权码 code。",
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    token_service: UserTokenService = request.app.state.user_token_service
    try:
        record = await token_service.complete_authorization(
            code=code,
            state=state_value,
        )
    except Exception as exc:
        logger.exception("飞书用户授权失败: %s", exc)
        return HTMLResponse(
            build_oauth_result_page(
                title="授权失败",
                description=str(exc),
            ),
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    return HTMLResponse(
        build_oauth_result_page(
            title="授权成功",
            description=(
                f"已成功绑定飞书账号：{record.name}。"
                "你现在可以回到飞书群里，再次发送“我今天有什么会议”或“我明天有会议吗”。"
            ),
        )
    )


@app.post("/webhook/feishu/event")
async def receive_feishu_event(
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict[str, int] | dict[str, str]:
    """接收飞书事件回调。"""

    payload = await request.json()
    current_settings: Settings = request.app.state.settings
    feishu_service: FeishuService = request.app.state.feishu_service

    if "encrypt" in payload:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="当前项目不支持 Encrypt Key，请先在飞书后台关闭该配置。",
        )

    if payload.get("type") == "url_verification":
        verification_request = UrlVerificationRequest.model_validate(payload)
        if not feishu_service.verify_callback_token(verification_request.token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="飞书 Verification Token 校验失败。",
            )
        return {"challenge": verification_request.challenge}

    callback_event = MessageCallbackEvent.model_validate(payload)
    if callback_event.header.app_id != current_settings.feishu_app_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="飞书 App ID 校验失败。",
        )

    if not feishu_service.verify_callback_token(callback_event.header.token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="飞书事件 token 校验失败。",
        )

    background_tasks.add_task(handle_message_event, request.app, callback_event)
    return {"code": 0}


async def handle_message_event(
    current_app: FastAPI,
    callback_event: MessageCallbackEvent,
) -> None:
    """异步处理飞书消息事件，避免阻塞回调确认。"""

    if callback_event.header.event_type != "im.message.receive_v1":
        return

    if callback_event.event.sender.sender_type == "bot":
        return

    feishu_service: FeishuService = current_app.state.feishu_service
    deepseek_service: DeepSeekService = current_app.state.deepseek_service
    user_token_service: UserTokenService = current_app.state.user_token_service
    current_settings: Settings = current_app.state.settings
    conversation_contexts: dict[str, ConversationContext] = current_app.state.conversation_contexts
    incoming_message = callback_event.event.message
    conversation_key = build_conversation_key(callback_event)

    user_text = extract_user_text(callback_event)
    logger.info(
        "收到飞书消息: message_id=%s, chat_id=%s, text=%s",
        incoming_message.message_id,
        incoming_message.chat_id,
        user_text[:200],
    )

    try:
        document_reference = extract_feishu_document_reference(user_text)

        if contains_legacy_feishu_doc_url(user_text):
            await feishu_service.reply_text(
                incoming_message.message_id,
                "当前版本只支持新版 /docx/ 文档链接，暂不支持旧版 /docs/ 链接。",
            )
            return

        if is_document_summary_request(user_text) and not document_reference:
            resolved = await resolve_document_request_from_message_detail(
                feishu_service=feishu_service,
                message_id=incoming_message.message_id,
            )
            if resolved is not None:
                user_text, document_reference = resolved

        if document_reference:
            remember_context(conversation_contexts, conversation_key, topic="document")
            await handle_document_summary(
                callback_event=callback_event,
                feishu_service=feishu_service,
                deepseek_service=deepseek_service,
                user_text=user_text,
                document_reference=document_reference,
                current_settings=current_settings,
            )
            return

        if is_document_summary_request(user_text):
            remember_context(conversation_contexts, conversation_key, topic="document")
            await feishu_service.reply_text(
                incoming_message.message_id,
                "我没有从这条消息里识别到可读取的飞书文档链接。"
                "请直接发送飞书文档复制链接（/docx/ 或 /wiki/）。"
                "如果你发的是文档卡片，还需要给应用开启消息查询权限："
                "im:message:readonly 和 im:message.group_msg。",
            )
            return

        calendar_intent = resolve_calendar_intent(
            user_text=user_text,
            context=get_context(conversation_contexts, conversation_key),
        )
        if calendar_intent is not None:
            remember_context(conversation_contexts, conversation_key, topic="calendar")

            if calendar_intent.needs_clarification:
                await feishu_service.reply_text(
                    incoming_message.message_id,
                    "你想查哪一天的会议？可以直接说“今天”“明天”或“后天”。",
                )
                return

            user_record = await user_token_service.get_valid_record_for_sender(
                callback_event.event.sender.sender_id
            )
            if user_record is None:
                await feishu_service.reply_text(
                    incoming_message.message_id,
                    build_calendar_authorization_reply(
                        token_service=user_token_service,
                        callback_event=callback_event,
                    ),
                )
                return

            await handle_personal_schedule_query(
                message_id=incoming_message.message_id,
                feishu_service=feishu_service,
                current_settings=current_settings,
                user_access_token=user_record.access_token,
                day_offset=calendar_intent.day_offset or 0,
                display_name=user_record.name,
            )
            return

        if not user_text:
            await feishu_service.reply_text(
                incoming_message.message_id,
                "当前只支持文本、富文本和包含可识别链接的文档消息。",
            )
            return

        reply_text = await deepseek_service.generate_reply(user_text)
        await feishu_service.reply_text(incoming_message.message_id, reply_text)
    except Exception as exc:
        logger.exception("处理飞书消息失败: %s", exc)
        await feishu_service.reply_text(
            incoming_message.message_id,
            f"处理失败：{exc}",
        )


async def resolve_document_request_from_message_detail(
    *,
    feishu_service: FeishuService,
    message_id: str,
) -> tuple[str, FeishuDocumentReference] | None:
    """通过消息详情再次尝试提取文档链接。"""

    try:
        snapshot = await feishu_service.get_message_snapshot(message_id)
    except Exception as exc:
        logger.warning("读取消息详情失败: message_id=%s, error=%s", message_id, exc)
        return None

    detail_text = extract_text_from_snapshot(snapshot)
    logger.info(
        "消息详情重试提取: message_id=%s, msg_type=%s, text=%s",
        snapshot.message_id,
        snapshot.message_type,
        detail_text[:200],
    )

    if contains_legacy_feishu_doc_url(detail_text):
        raise RuntimeError("当前版本只支持新版 /docx/ 文档链接，暂不支持旧版 /docs/ 链接。")

    document_reference = extract_feishu_document_reference(detail_text)
    if not document_reference:
        return None

    return detail_text, document_reference


def extract_text_from_snapshot(snapshot: FeishuMessageSnapshot) -> str:
    """从消息查询结果中提取可读文本。"""

    return extract_message_text(
        snapshot.message_type,
        snapshot.content,
        snapshot.mentions,
    )


def is_document_summary_request(user_text: str) -> bool:
    """判断当前消息是否像是在请求文档总结。"""

    if not user_text:
        return False

    has_summary_intent = any(keyword in user_text for keyword in DOCUMENT_SUMMARY_KEYWORDS)
    has_document_hint = any(keyword in user_text for keyword in DOCUMENT_HINT_KEYWORDS)
    has_doc_link_hint = "/docx/" in user_text or "/wiki/" in user_text or "/docs/" in user_text
    return (has_summary_intent and has_document_hint) or has_doc_link_hint


def resolve_calendar_intent(
    *,
    user_text: str,
    context: ConversationContext | None,
) -> CalendarIntent | None:
    """解析日历查询意图，并支持短期上下文承接。"""

    if not user_text:
        return None

    normalized_text = "".join(user_text.split())
    if not normalized_text:
        return None

    day_offset = extract_day_offset(normalized_text)
    has_schedule_keyword = contains_schedule_keyword(normalized_text)
    has_recent_calendar_context = context is not None and context.topic == "calendar"

    if has_schedule_keyword:
        if day_offset is not None:
            return CalendarIntent(day_offset=day_offset, needs_clarification=False)
        return CalendarIntent(day_offset=None, needs_clarification=True)

    if has_recent_calendar_context and day_offset is not None:
        return CalendarIntent(day_offset=day_offset, needs_clarification=False)

    return None


def contains_schedule_keyword(user_text: str) -> bool:
    """判断文本里是否在谈论会议或日程。"""

    return any(keyword in user_text for keyword in SCHEDULE_KEYWORDS)


def extract_day_offset(user_text: str) -> int | None:
    """从文本里抽取相对日期偏移。"""

    for date_text, day_offset in DATE_OFFSET_BY_TEXT.items():
        if date_text in user_text:
            return day_offset
    return None


async def handle_document_summary(
    *,
    callback_event: MessageCallbackEvent,
    feishu_service: FeishuService,
    deepseek_service: DeepSeekService,
    user_text: str,
    document_reference: FeishuDocumentReference,
    current_settings: Settings,
) -> None:
    """读取飞书文档并返回总结结果。"""

    document_title, document_content = await feishu_service.get_document_snapshot(
        document_reference
    )

    truncated_content = document_content[: current_settings.document_summary_max_chars]
    was_truncated = len(document_content) > len(truncated_content)
    user_request = user_text.replace(document_reference.url, " ").strip()

    summary_text = await deepseek_service.generate_document_summary(
        document_title=document_title,
        document_content=truncated_content,
        user_request=user_request,
    )

    if was_truncated:
        summary_text = (
            f"《{document_title}》内容较长，本次基于前 "
            f"{current_settings.document_summary_max_chars} 个字符生成总结。\n\n"
            f"{summary_text}"
        )
    else:
        summary_text = f"《{document_title}》总结如下：\n\n{summary_text}"

    await feishu_service.reply_text(
        callback_event.event.message.message_id,
        summary_text,
    )


async def handle_personal_schedule_query(
    *,
    message_id: str,
    feishu_service: FeishuService,
    current_settings: Settings,
    user_access_token: str,
    day_offset: int,
    display_name: str,
) -> None:
    """读取指定用户自己的会议安排并直接回复。"""

    target_calendar = await feishu_service.get_user_target_calendar(user_access_token)
    day_start, day_end, display_tz = get_day_time_range(current_settings, day_offset)
    events = await feishu_service.list_user_calendar_events(
        user_access_token=user_access_token,
        calendar_id=target_calendar.calendar_id,
        start_time=int(day_start.timestamp()),
        end_time=int(day_end.timestamp()),
    )
    active_events = [event for event in events if event.status != "cancelled"]

    reply_text = build_schedule_reply(
        calendar=target_calendar,
        events=active_events,
        day_start=day_start,
        display_tz=display_tz,
        owner_name=display_name,
    )
    await feishu_service.reply_text(message_id, reply_text)


def get_day_time_range(
    current_settings: Settings,
    day_offset: int,
) -> tuple[datetime, datetime, timezone]:
    """按配置时区生成目标日期的查询范围。"""

    display_tz = timezone(
        timedelta(hours=current_settings.calendar_timezone_offset_hours),
        name=current_settings.calendar_timezone_name,
    )
    now = datetime.now(display_tz)
    day_start = datetime.combine(
        now.date() + timedelta(days=day_offset),
        clock_time.min,
        tzinfo=display_tz,
    )
    day_end = day_start + timedelta(days=1)
    return day_start, day_end, display_tz


def build_schedule_reply(
    *,
    calendar: FeishuCalendar,
    events: list[FeishuCalendarEvent],
    day_start: datetime,
    display_tz: timezone,
    owner_name: str,
) -> str:
    """把目标日期的会议列表组装成适合群聊阅读的文本。"""

    header = f"{owner_name} 在 {day_start:%Y-%m-%d} 的会议安排："
    calendar_hint = f"当前读取的是日历「{calendar.summary}」。"

    if not events:
        return "\n".join([header, "当天没有查到会议。", calendar_hint])

    lines = [header]
    for index, event in enumerate(events, start=1):
        line = f"{index}. {format_event_time(event, display_tz)} {event.summary}"
        extras: list[str] = []
        if event.location:
            extras.append(f"地点：{event.location}")
        status_text = translate_event_status(event.status)
        if status_text:
            extras.append(f"状态：{status_text}")
        if extras:
            line = f"{line} | {'；'.join(extras)}"
        lines.append(line)

    lines.append(calendar_hint)
    return "\n".join(lines)


def format_event_time(event: FeishuCalendarEvent, display_tz: timezone) -> str:
    """格式化单个日程的时间范围。"""

    if event.is_all_day or event.start_time.date:
        if event.start_time.date and event.end_time.date:
            if event.start_time.date != event.end_time.date:
                return f"全天 {event.start_time.date} 至 {event.end_time.date}"
        return "全天"

    start_dt = event.start_time.to_datetime(display_tz)
    end_dt = event.end_time.to_datetime(display_tz)
    if start_dt and end_dt:
        return f"{start_dt:%H:%M}-{end_dt:%H:%M}"
    if start_dt:
        return f"{start_dt:%H:%M} 开始"
    return "时间待定"


def translate_event_status(status: str) -> str:
    """把飞书事件状态转成更好懂的中文。"""

    normalized_status = status.strip().lower()
    if normalized_status in {"", "confirmed"}:
        return ""
    if normalized_status == "tentative":
        return "待确认"
    if normalized_status == "cancelled":
        return "已取消"
    return normalized_status


def build_conversation_key(callback_event: MessageCallbackEvent) -> str:
    """按会话和发送人构造上下文键。"""

    sender_id = callback_event.event.sender.sender_id
    sender_identity = sender_id.open_id or sender_id.user_id or sender_id.union_id or "unknown"
    return f"{callback_event.event.message.chat_id}:{sender_identity}"


def get_context(
    conversation_contexts: dict[str, ConversationContext],
    conversation_key: str,
) -> ConversationContext | None:
    """读取仍在有效期内的上下文。"""

    context = conversation_contexts.get(conversation_key)
    if context is None:
        return None

    if time.time() - context.updated_at > SCHEDULE_CONTEXT_TTL_SECONDS:
        conversation_contexts.pop(conversation_key, None)
        return None

    return context


def remember_context(
    conversation_contexts: dict[str, ConversationContext],
    conversation_key: str,
    *,
    topic: str,
) -> None:
    """更新最近一次可承接的会话主题。"""

    prune_expired_contexts(conversation_contexts)
    conversation_contexts[conversation_key] = ConversationContext(
        topic=topic,
        updated_at=time.time(),
    )


def prune_expired_contexts(
    conversation_contexts: dict[str, ConversationContext],
) -> None:
    """清理超时上下文，避免字典无限增长。"""

    now = time.time()
    expired_keys = [
        key
        for key, context in conversation_contexts.items()
        if now - context.updated_at > SCHEDULE_CONTEXT_TTL_SECONDS
    ]
    for key in expired_keys:
        conversation_contexts.pop(key, None)


def build_calendar_authorization_reply(
    *,
    token_service: UserTokenService,
    callback_event: MessageCallbackEvent,
) -> str:
    """生成让用户先完成授权的提示。"""

    sender_open_id = callback_event.event.sender.sender_id.open_id
    chat_id = callback_event.event.message.chat_id
    try:
        login_url = token_service.build_login_url(
            sender_open_id=sender_open_id,
            chat_id=chat_id,
        )
    except Exception as exc:
        return (
            "要查询你自己的飞书日历，需要先完成一次用户授权。"
            f"但当前授权入口还没配置好：{exc}"
        )

    return (
        "要查询你自己的飞书日历，需要先完成一次授权。\n"
        f"请点击这里授权：{login_url}\n"
        "授权成功后，回到飞书群里重新发送“我今天有什么会议”或“我明天有会议吗”。"
    )


def build_oauth_result_page(*, title: str, description: str) -> str:
    """返回一个简洁的 OAuth 结果页面。"""

    safe_title = html.escape(title)
    safe_description = html.escape(description)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_title}</title>
  <style>
    body {{
      margin: 0;
      font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      background: linear-gradient(135deg, #f4f7fb, #eaf0f8);
      color: #1f2937;
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    .card {{
      width: min(560px, calc(100vw - 32px));
      background: #ffffff;
      border-radius: 20px;
      padding: 32px;
      box-shadow: 0 18px 48px rgba(15, 23, 42, 0.12);
    }}
    h1 {{
      margin: 0 0 16px;
      font-size: 28px;
    }}
    p {{
      margin: 0;
      line-height: 1.7;
      font-size: 16px;
    }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{safe_title}</h1>
    <p>{safe_description}</p>
  </div>
</body>
</html>"""
