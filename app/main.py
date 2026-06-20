from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, status

from app.core.settings import Settings, get_settings
from app.models.feishu import MessageCallbackEvent, UrlVerificationRequest
from app.services.deepseek import DeepSeekService
from app.services.feishu import FeishuService, extract_user_text


settings = get_settings()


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
    version="0.1.0",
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

    user_text = extract_user_text(callback_event)
    if not user_text:
        await feishu_service.reply_text(
            callback_event.event.message.message_id,
            "当前只支持文本消息。",
        )
        return

    reply_text = await deepseek_service.generate_reply(user_text)
    await feishu_service.reply_text(
        callback_event.event.message.message_id,
        reply_text,
    )
