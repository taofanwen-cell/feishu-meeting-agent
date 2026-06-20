from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class UrlVerificationRequest(BaseModel):
    """飞书请求地址验证请求。"""

    model_config = ConfigDict(extra="ignore")

    challenge: str
    token: str
    type: Literal["url_verification"]


class MentionUserId(BaseModel):
    """被提及对象的身份信息。"""

    model_config = ConfigDict(extra="ignore")

    open_id: str | None = None
    user_id: str | None = None
    union_id: str | None = None


class Mention(BaseModel):
    """消息中的 @ 信息。"""

    model_config = ConfigDict(extra="ignore")

    key: str
    id: MentionUserId | None = None
    mentioned_type: str
    name: str | None = None


class EventSenderId(BaseModel):
    """消息发送者身份。"""

    model_config = ConfigDict(extra="ignore")

    open_id: str | None = None
    user_id: str | None = None
    union_id: str | None = None


class EventSender(BaseModel):
    """消息发送者。"""

    model_config = ConfigDict(extra="ignore")

    sender_id: EventSenderId
    sender_type: str
    tenant_key: str


class EventMessage(BaseModel):
    """飞书消息主体。"""

    model_config = ConfigDict(extra="ignore")

    message_id: str
    chat_id: str
    chat_type: str
    message_type: str
    content: str
    mentions: list[Mention] = Field(default_factory=list)


class MessageEventBody(BaseModel):
    """事件内容。"""

    model_config = ConfigDict(extra="ignore")

    sender: EventSender
    message: EventMessage


class EventHeader(BaseModel):
    """事件头。"""

    model_config = ConfigDict(extra="ignore")

    event_id: str
    event_type: str
    token: str
    app_id: str
    tenant_key: str


class MessageCallbackEvent(BaseModel):
    """飞书 v2.0 事件回调。"""

    model_config = ConfigDict(extra="ignore")

    schema_version: str = Field(alias="schema")
    header: EventHeader
    event: MessageEventBody
