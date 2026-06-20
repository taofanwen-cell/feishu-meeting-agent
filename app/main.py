import logging
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, status

from app.core.settings import Settings, get_settings
from app.models.feishu import MessageCallbackEvent, UrlVerificationRequest
from app.services.deepseek import DeepSeekService
from app.services.feishu import (
    FeishuDocumentReference,
    FeishuMessageSnapshot,
    FeishuService,
    contains_legacy_feishu_doc_url,
    extract_feishu_document_reference,
    extract_message_text,
    extract_user_text,
)


settings = get_settings()
logger = logging.getLogger(__name__)

DOCUMENT_SUMMARY_KEYWORDS = ("总结", "摘要", "概括", "提炼", "梳理")
DOCUMENT_HINT_KEYWORDS = ("文档", "飞书文档", "wiki", "docx", "知识库")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """初始化应用级服务。"""

    app.state.settings = settings
    app.state.deepseek_service = DeepSeekService(settings)
    app.state.feishu_service = FeishuService(settings)

    try:
        yield
    finally:
        await app.state.deepseek_service.close()
        await app.state.feishu_service.close()


app = FastAPI(
    title="feishu-agent",
    version="0.2.1",
    lifespan=lifespan,
)


@app.get("/health")
async def health() -> dict[str, str]:
    """健康检查接口。"""

    return {"status": "ok"}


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
            detail="当前项目不支持 Encrypt Key，请在飞书后台关闭 Encrypt Key。",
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
    current_settings: Settings = current_app.state.settings
    incoming_message = callback_event.event.message

    user_text = extract_user_text(callback_event)
    logger.info(
        "收到飞书消息: message_id=%s, message_type=%s, text=%s",
        incoming_message.message_id,
        incoming_message.message_type,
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
            await feishu_service.reply_text(
                incoming_message.message_id,
                "我没有从这条消息里识别到可读取的飞书文档链接。"
                "请直接发送飞书文档复制链接（/docx/ 或 /wiki/）。"
                "如果你发的是文档卡片，还需要给应用开启消息查询权限："
                "im:message:readonly 和 im:message.group_msg。",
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
