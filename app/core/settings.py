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

    feishu_app_id: str
    feishu_app_secret: str
    feishu_verification_token: str
    feishu_base_url: str = "https://open.feishu.cn"
    feishu_reply_in_thread: bool = False

    deepseek_api_key: str
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-v4-flash"
    deepseek_system_prompt: str = (
        "你是一个飞书机器人，请直接、准确、简洁地使用中文回复用户。"
    )
    deepseek_document_summary_prompt: str = (
        "你是一个文档总结助手。"
        "请基于用户给出的飞书文档正文，用中文输出简洁、准确、结构化的总结。"
        "优先给出：1. 核心结论；2. 关键待办；3. 风险、问题或待确认项。"
        "如果原文没有提到某类信息，就明确写“未提及”，不要编造。"
    )
    document_summary_max_chars: int = 12000

    http_timeout_seconds: float = 30.0


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """缓存配置，避免重复读取环境变量。"""

    return Settings()
