from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """项目运行配置。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "dev"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_public_base_url: str | None = None

    feishu_app_id: str
    feishu_app_secret: str
    feishu_verification_token: str
    feishu_base_url: str = "https://open.feishu.cn"
    feishu_reply_in_thread: bool = False
    feishu_calendar_default_id: str | None = None
    feishu_bot_display_names: str = "AgentTest_1"
    feishu_oauth_redirect_uri: str | None = None
    feishu_oauth_redirect_path: str = "/auth/feishu/callback"
    feishu_oauth_scope: str = (
        "offline_access auth:user.id:read "
        "calendar:calendar:readonly calendar:calendar.event:read "
        "calendar:calendar.event:create"
    )
    feishu_oauth_state_ttl_seconds: int = 600

    calendar_timezone_name: str = "Asia/Shanghai"
    calendar_timezone_offset_hours: int = 8

    deepseek_api_key: str
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-v4-flash"
    deepseek_system_prompt: str = "你是一个飞书机器人，请直接、准确、简洁地使用中文回复用户。"
    document_summary_max_chars: int = 12000

    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_session_ttl_seconds: int = 86400
    redis_history_ttl_seconds: int = 86400
    redis_result_ttl_seconds: int = 86400
    orchestrator_history_limit: int = 10

    user_token_store_path: str = "runtime_data/user_tokens.json"
    user_access_token_refresh_buffer_seconds: int = 300

    http_timeout_seconds: float = 30.0


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """缓存配置，避免重复读取环境变量。"""

    return Settings()
