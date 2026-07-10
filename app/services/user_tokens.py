import asyncio
import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from app.core.settings import Settings
from app.models.feishu import EventSenderId
from app.services.feishu import FeishuService, FeishuUserProfile, FeishuUserTokenBundle


@dataclass(slots=True)
class StoredUserToken:
    """本地保存的用户授权记录。"""

    open_id: str | None
    user_id: str | None
    union_id: str | None
    name: str
    access_token: str
    refresh_token: str | None
    access_token_expires_at: float
    refresh_token_expires_at: float | None
    scope: str
    token_type: str
    updated_at: float


class UserTokenService:
    """负责 OAuth 授权链接、本地 token 存储与自动刷新。"""

    def __init__(self, settings: Settings, feishu_service: FeishuService) -> None:
        self._settings = settings
        self._feishu_service = feishu_service
        self._store_path = Path(settings.user_token_store_path)
        self._lock = asyncio.Lock()
        self._records: dict[str, StoredUserToken] = self._load_records()

    def build_login_url(
        self,
        *,
        sender_open_id: str | None,
        chat_id: str | None,
    ) -> str:
        """生成先落本地登录入口、再跳飞书授权页的链接。"""

        public_base_url = self._get_public_base_url()
        query = {
            "sender_open_id": sender_open_id or "",
            "chat_id": chat_id or "",
        }
        return f"{public_base_url}/auth/feishu/login?{urlencode(query)}"

    def build_authorize_url(
        self,
        *,
        sender_open_id: str | None,
        chat_id: str | None,
    ) -> str:
        """生成真正跳转到飞书 OAuth 的链接。"""

        query = {
            "client_id": self._settings.feishu_app_id,
            "response_type": "code",
            "redirect_uri": self.get_redirect_uri(),
            "state": self._build_state(
                sender_open_id=sender_open_id,
                chat_id=chat_id,
            ),
        }
        scope = self._settings.feishu_oauth_scope.strip()
        if scope:
            query["scope"] = scope

        return (
            "https://accounts.feishu.cn/open-apis/authen/v1/authorize?"
            f"{urlencode(query)}"
        )

    async def complete_authorization(
        self,
        *,
        code: str,
        state: str | None,
    ) -> StoredUserToken:
        """消费授权码，保存并返回用户授权记录。"""

        state_payload = self._decode_state(state)
        token_bundle = await self._feishu_service.exchange_code_for_user_access_token(
            code=code,
            redirect_uri=self.get_redirect_uri(),
        )
        user_profile = await self._feishu_service.get_user_profile(token_bundle.access_token)
        self._validate_authorized_user(state_payload, user_profile)

        record = self._build_record(user_profile=user_profile, token_bundle=token_bundle)
        async with self._lock:
            self._records[self._get_record_key(record)] = record
            self._save_records()
        return record

    async def get_valid_record_for_sender(
        self,
        sender_id: EventSenderId,
    ) -> StoredUserToken | None:
        """按发消息人的飞书身份获取一个仍然可用的授权记录。"""

        async with self._lock:
            record = self._find_record_by_sender_id(sender_id)
            if record is None:
                return None

            if self._is_refresh_token_expired(record):
                self._delete_record(record)
                self._save_records()
                return None

            if not self._should_refresh_access_token(record):
                return record

        if not record.refresh_token:
            async with self._lock:
                self._delete_record(record)
                self._save_records()
            return None

        try:
            refreshed_bundle = await self._feishu_service.refresh_user_access_token(
                refresh_token=record.refresh_token
            )
        except Exception:
            async with self._lock:
                self._delete_record(record)
                self._save_records()
            return None

        refreshed_record = self._refresh_record(record, refreshed_bundle)
        async with self._lock:
            self._records[self._get_record_key(refreshed_record)] = refreshed_record
            if self._get_record_key(refreshed_record) != self._get_record_key(record):
                self._delete_record(record)
            self._save_records()
        return refreshed_record

    @staticmethod
    def has_scope(record: StoredUserToken, scope_name: str) -> bool:
        """判断一条授权记录是否包含指定 scope。"""

        granted_scopes = {
            item.strip()
            for item in str(record.scope or "").split()
            if item.strip()
        }
        return scope_name in granted_scopes

    @classmethod
    def has_any_scope(
        cls,
        record: StoredUserToken,
        scope_names: tuple[str, ...] | list[str],
    ) -> bool:
        """判断授权记录是否至少具备一项候选 scope。"""

        return any(cls.has_scope(record, scope_name) for scope_name in scope_names)

    def get_redirect_uri(self) -> str:
        """返回当前 OAuth 回调地址。"""

        if self._settings.feishu_oauth_redirect_uri:
            return self._settings.feishu_oauth_redirect_uri.strip()
        return (
            f"{self._get_public_base_url()}"
            f"{self._settings.feishu_oauth_redirect_path}"
        )

    def _get_public_base_url(self) -> str:
        """返回当前服务的公网访问根地址。"""

        public_base_url = (self._settings.app_public_base_url or "").strip().rstrip("/")
        if not public_base_url:
            raise RuntimeError(
                "当前未配置 APP_PUBLIC_BASE_URL，无法生成飞书 OAuth 授权链接。"
            )
        return public_base_url

    def _build_state(
        self,
        *,
        sender_open_id: str | None,
        chat_id: str | None,
    ) -> str:
        """构造带签名的 OAuth state。"""

        payload = {
            "sender_open_id": sender_open_id,
            "chat_id": chat_id,
            "issued_at": int(time.time()),
            "nonce": uuid.uuid4().hex,
        }
        payload_bytes = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        signature = hmac.new(
            self._settings.feishu_app_secret.encode("utf-8"),
            payload_bytes,
            hashlib.sha256,
        ).hexdigest()
        encoded_payload = base64.urlsafe_b64encode(payload_bytes).decode("utf-8").rstrip("=")
        return f"{encoded_payload}.{signature}"

    def _decode_state(self, state: str | None) -> dict[str, Any]:
        """校验并解析 state。"""

        if not state:
            raise RuntimeError("授权回调缺少 state，无法确认授权来源。")

        encoded_payload, dot, signature = state.partition(".")
        if not dot or not signature:
            raise RuntimeError("授权回调里的 state 格式不正确。")

        payload_bytes = base64.urlsafe_b64decode(_restore_base64_padding(encoded_payload))
        expected_signature = hmac.new(
            self._settings.feishu_app_secret.encode("utf-8"),
            payload_bytes,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(signature, expected_signature):
            raise RuntimeError("授权回调里的 state 校验失败。")

        payload = json.loads(payload_bytes.decode("utf-8"))
        issued_at = int(payload.get("issued_at") or 0)
        if time.time() - issued_at > self._settings.feishu_oauth_state_ttl_seconds:
            raise RuntimeError("授权链接已过期，请重新从飞书消息里点击授权链接。")

        return payload

    def _validate_authorized_user(
        self,
        state_payload: dict[str, Any],
        user_profile: FeishuUserProfile,
    ) -> None:
        """确认发起授权的人和完成授权的人是同一个飞书账号。"""

        expected_open_id = str(state_payload.get("sender_open_id") or "").strip()
        if expected_open_id and user_profile.open_id and user_profile.open_id != expected_open_id:
            raise RuntimeError(
                "完成授权的飞书账号和群里发起查询的账号不一致，请使用同一个飞书账号重新授权。"
            )

    def _build_record(
        self,
        *,
        user_profile: FeishuUserProfile,
        token_bundle: FeishuUserTokenBundle,
    ) -> StoredUserToken:
        """把授权结果转换成可落盘的记录。"""

        now = time.time()
        return StoredUserToken(
            open_id=user_profile.open_id,
            user_id=user_profile.user_id,
            union_id=user_profile.union_id,
            name=user_profile.name,
            access_token=token_bundle.access_token,
            refresh_token=token_bundle.refresh_token,
            access_token_expires_at=now + max(token_bundle.expires_in, 0),
            refresh_token_expires_at=(
                now + token_bundle.refresh_token_expires_in
                if token_bundle.refresh_token_expires_in
                else None
            ),
            scope=token_bundle.scope,
            token_type=token_bundle.token_type,
            updated_at=now,
        )

    def _refresh_record(
        self,
        record: StoredUserToken,
        token_bundle: FeishuUserTokenBundle,
    ) -> StoredUserToken:
        """把刷新后的 token 覆盖到原记录上。"""

        now = time.time()
        return StoredUserToken(
            open_id=record.open_id,
            user_id=record.user_id,
            union_id=record.union_id,
            name=record.name,
            access_token=token_bundle.access_token,
            refresh_token=token_bundle.refresh_token,
            access_token_expires_at=now + max(token_bundle.expires_in, 0),
            refresh_token_expires_at=(
                now + token_bundle.refresh_token_expires_in
                if token_bundle.refresh_token_expires_in
                else record.refresh_token_expires_at
            ),
            scope=token_bundle.scope or record.scope,
            token_type=token_bundle.token_type or record.token_type,
            updated_at=now,
        )

    def _should_refresh_access_token(self, record: StoredUserToken) -> bool:
        """判断 access_token 是否临近过期。"""

        return (
            record.access_token_expires_at - self._settings.user_access_token_refresh_buffer_seconds
            <= time.time()
        )

    def _is_refresh_token_expired(self, record: StoredUserToken) -> bool:
        """判断 refresh_token 是否已不可用。"""

        return bool(
            record.refresh_token_expires_at and record.refresh_token_expires_at <= time.time()
        )

    def _find_record_by_sender_id(self, sender_id: EventSenderId) -> StoredUserToken | None:
        """用 open_id / user_id / union_id 任一匹配本地记录。"""

        for record in self._records.values():
            if sender_id.open_id and record.open_id == sender_id.open_id:
                return record
            if sender_id.user_id and record.user_id == sender_id.user_id:
                return record
            if sender_id.union_id and record.union_id == sender_id.union_id:
                return record
        return None

    def _delete_record(self, record: StoredUserToken) -> None:
        """删除一条旧记录。"""

        self._records.pop(self._get_record_key(record), None)

    def _get_record_key(self, record: StoredUserToken) -> str:
        """选择稳定键保存记录。"""

        for candidate in (record.open_id, record.union_id, record.user_id):
            text = str(candidate or "").strip()
            if text:
                return text
        raise RuntimeError("授权用户缺少可用于绑定的飞书身份字段。")

    def _load_records(self) -> dict[str, StoredUserToken]:
        """启动时从磁盘加载记录。"""

        if not self._store_path.exists():
            return {}

        payload = json.loads(self._store_path.read_text(encoding="utf-8"))
        records: dict[str, StoredUserToken] = {}
        for key, value in payload.items():
            records[key] = StoredUserToken(**value)
        return records

    def _save_records(self) -> None:
        """把记录写回磁盘。"""

        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            key: asdict(record)
            for key, record in self._records.items()
        }
        self._store_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def _restore_base64_padding(encoded_text: str) -> str:
    """恢复 base64 缺失的 padding。"""

    missing_padding = len(encoded_text) % 4
    if missing_padding == 0:
        return encoded_text
    return encoded_text + ("=" * (4 - missing_padding))
