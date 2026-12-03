from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_name: str = "Bank RAG BFF"
    api_v1_prefix: str = "/api/v1"

    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 720

    database_url: str = "sqlite:///./bank_rag.db"

    # 演示用固定账号（假登录）：仅 root 可登录，视为超级管理员
    root_username: str = "root"
    root_password: str = "123"

    # RAGFlow 对接（路线 A：RAGFlow 作 RAG 内核）
    ragflow_base_url: str = "http://localhost:9380"
    ragflow_api_key: str = ""
    ragflow_embedding_model: str = "BAAI/bge-small-zh-v1.5@Builtin"
    ragflow_parser_id: str = "naive"
    ragflow_dataset_id: str = ""
    ragflow_chat_id: str = ""

    # 检索与问答参数
    similarity_threshold: float = 0.15
    retrieval_top_k: int = 5
    history_turns: int = 6

    upload_dir: str = "./data/uploads"
    max_upload_mb: int = 50


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()