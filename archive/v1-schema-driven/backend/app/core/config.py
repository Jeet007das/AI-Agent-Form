"""Application settings, read from the environment and the repo-root `.env` file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent

AppEnv = Literal["local", "test", "staging", "production"]
LlmProviderName = Literal["ollama", "openai_compatible", "bedrock", "mock"]

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal", "ollama"}


def _is_local_url(url: str) -> bool:
    return (urlparse(url).hostname or "") in _LOCAL_HOSTS


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: AppEnv = "local"
    log_level: str = "INFO"
    database_url: str = "postgresql+psycopg://app:change_me@localhost:5432/form_assistant"
    cors_origins: str = "http://localhost:5173"
    contracts_dir: Path = REPO_ROOT / "contracts"

    auth_mode: Literal["development", "jwt"] = "development"
    jwt_issuer: str = ""
    jwt_audience: str = ""
    jwt_jwks_url: str = ""
    jwt_tenant_claim: str = "tid"

    llm_provider: LlmProviderName = "ollama"
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""
    llm_timeout_seconds: float = Field(default=45, gt=0, le=600)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    llm_temperature: float = Field(default=0.0, ge=0, le=2)
    llm_structured_output: Literal["json_schema", "json_object"] = "json_schema"
    llm_max_output_tokens: int = Field(default=2048, ge=256, le=16384)
    aws_region: str = ""

    max_message_chars: int = Field(default=8000, ge=100, le=100_000)
    max_table_rows: int = Field(default=200, ge=1, le=5000)
    max_request_bytes: int = Field(default=262_144, ge=4096)
    session_ttl_days: int = Field(default=7, ge=1)
    rate_limit_turns_per_minute: int = Field(default=20, ge=1)
    rate_limit_sessions_per_minute: int = Field(default=10, ge=1)
    graph_turn_timeout_seconds: float = Field(default=180, gt=0)

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def psycopg_dsn(self) -> str:
        """The same database as DATABASE_URL, in the plain form psycopg and LangGraph expect."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)

    @property
    def effective_llm_base_url(self) -> str:
        if self.llm_base_url:
            return self.llm_base_url.rstrip("/")
        if self.llm_provider == "ollama":
            return "http://localhost:11434"
        return ""

    @property
    def is_dev_like(self) -> bool:
        return self.app_env in ("local", "test")

    def config_problems(self) -> list[str]:
        """Configuration problems that make the service not ready. Staging and production refuse to start."""
        problems: list[str] = []
        if self.llm_provider == "mock" and not self.is_dev_like:
            problems.append("LLM_PROVIDER=mock is allowed only when APP_ENV is local or test")
        if self.llm_provider != "mock" and not self.llm_model:
            problems.append("LLM_MODEL is required")
        if self.llm_provider == "openai_compatible":
            if not self.llm_base_url:
                problems.append("LLM_BASE_URL is required for LLM_PROVIDER=openai_compatible")
            elif not self.llm_api_key.get_secret_value() and not _is_local_url(self.llm_base_url):
                problems.append("LLM_API_KEY is required for a non-local openai_compatible endpoint")
        if self.llm_provider == "bedrock" and not self.aws_region:
            problems.append("AWS_REGION is required for LLM_PROVIDER=bedrock")
        if self.auth_mode == "development" and not self.is_dev_like:
            problems.append("AUTH_MODE=development is allowed only when APP_ENV is local or test")
        if self.auth_mode == "jwt" and not (self.jwt_issuer and self.jwt_audience and self.jwt_jwks_url):
            problems.append("AUTH_MODE=jwt needs JWT_ISSUER, JWT_AUDIENCE and JWT_JWKS_URL")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
