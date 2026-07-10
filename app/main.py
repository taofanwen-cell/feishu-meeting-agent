import asyncio
import html
import logging
import re
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.agents.calendar_agent import CalendarAgent
from app.agents.chat_agent import ChatAgent
from app.agents.document_agent import DocumentAgent
from app.agents.orchestrator import Orchestrator
from app.core.settings import Settings, get_settings
from app.models.feishu import MessageCallbackEvent, UrlVerificationRequest
from app.services.deepseek import DeepSeekService
from app.services.feishu import FeishuService, extract_user_text
from app.services.redis_service import RedisService
from app.services.state_manager import StateManager
from app.services.user_tokens import UserTokenService


settings = get_settings()
logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """初始化应用级服务。"""

    feishu_service = FeishuService(settings)
    redis_service = RedisService(settings)
    await redis_service.connect()

    deepseek_service = DeepSeekService(settings)
    user_token_service = UserTokenService(settings, feishu_service)
    state_manager = StateManager(settings, redis_service)

    chat_agent = ChatAgent(settings, deepseek_service)
    document_agent = DocumentAgent(settings, feishu_service, deepseek_service)
    calendar_agent = CalendarAgent(settings, feishu_service, user_token_service)
    orchestrator = Orchestrator(
        settings,
        deepseek_service,
        state_manager,
        chat_agent=chat_agent,
        document_agent=document_agent,
        calendar_agent=calendar_agent,
    )

    app.state.settings = settings
    app.state.deepseek_service = deepseek_service
    app.state.feishu_service = feishu_service
    app.state.redis_service = redis_service
    app.state.user_token_service = user_token_service
    app.state.state_manager = state_manager
    app.state.orchestrator = orchestrator

    try:
        yield
    finally:
        await redis_service.close()
        await deepseek_service.close()
        await feishu_service.close()


app = FastAPI(
    title="feishu-agent",
    version="0.6.0",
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
                "你现在可以回到飞书群里，再次发送“我今天有什么会议”，"
                "或者发送“把刚才文档里的待办加到日历里”。"
            ),
        )
    )


@app.post("/webhook/feishu/event")
async def receive_feishu_event(
    request: Request,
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

    asyncio.create_task(dispatch_message_event(request.app, callback_event))
    return {"code": 0}


async def dispatch_message_event(
    current_app: FastAPI,
    callback_event: MessageCallbackEvent,
) -> None:
    """把实际处理放进独立任务，避免依赖响应生命周期。"""

    try:
        await handle_message_event(current_app, callback_event)
    except Exception as exc:
        logger.exception("异步消息任务执行失败: %s", exc)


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
    orchestrator: Orchestrator = current_app.state.orchestrator
    incoming_message = callback_event.event.message
    sender_id = callback_event.event.sender.sender_id

    user_text = extract_user_text(callback_event)
    user_text = normalize_incoming_user_text(user_text, current_app.state.settings)
    logger.info(
        "收到飞书消息: message_id=%s chat_id=%s text=%s",
        incoming_message.message_id,
        incoming_message.chat_id,
        user_text[:200],
    )

    if not user_text:
        await feishu_service.reply_text(
            incoming_message.message_id,
            "当前只支持文本、富文本以及可解析出飞书文档链接的消息。",
        )
        return

    try:
        user_id = build_user_identity_key(sender_id)
        reply_text = await orchestrator.handle_message(
            user_id=user_id,
            sender_id=sender_id,
            chat_id=incoming_message.chat_id,
            message_id=incoming_message.message_id,
            user_text=user_text,
        )
        logger.info(
            "准备回复飞书消息: message_id=%s reply=%s",
            incoming_message.message_id,
            reply_text[:200],
        )
        await feishu_service.reply_text(incoming_message.message_id, reply_text)
        logger.info("飞书消息回复成功: message_id=%s", incoming_message.message_id)
    except Exception as exc:
        logger.exception("处理飞书消息失败: %s", exc)
        await feishu_service.reply_text(
            incoming_message.message_id,
            f"处理失败：{exc}",
        )


def build_user_identity_key(sender_id) -> str:
    """按 open_id > user_id > union_id 的优先级构造状态键。"""

    for candidate in (sender_id.open_id, sender_id.user_id, sender_id.union_id):
        text = str(candidate or "").strip()
        if text:
            return text
    raise RuntimeError("当前消息发送者缺少可用的飞书身份字段。")


def normalize_incoming_user_text(user_text: str, current_settings: Settings) -> str:
    """清理飞书回调里可能残留的机器人显示名提及。"""

    normalized_text = " ".join((user_text or "").split())
    if not normalized_text.startswith("@"):
        return normalized_text

    raw_display_names = current_settings.feishu_bot_display_names or ""
    display_names = [name.strip() for name in raw_display_names.split(",") if name.strip()]
    for display_name in display_names:
        pattern = rf"^@{re.escape(display_name)}(?:\s+|$)"
        cleaned_text = re.sub(pattern, "", normalized_text, count=1).strip()
        if cleaned_text != normalized_text:
            return cleaned_text

    return normalized_text


def build_oauth_result_page(*, title: str, description: str) -> str:
    """返回一个简洁的 OAuth 结果页。"""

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
