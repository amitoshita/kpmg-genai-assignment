"""Application settings, loaded once from environment / .env.

All secrets are `SecretStr` so they never show up in reprs, logs or tracebacks.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Azure OpenAI
    azure_openai_endpoint: str = ""
    azure_openai_api_key: SecretStr = SecretStr("")
    azure_openai_api_version: str = "2024-10-21"
    azure_openai_deployment_gpt4o: str = "gpt-4o"
    azure_openai_deployment_gpt4o_mini: str = "gpt-4o-mini"
    azure_openai_deployment_embedding: str = "text-embedding-ada-002"

    # Azure Document Intelligence
    azure_document_intelligence_endpoint: str = ""
    azure_document_intelligence_key: SecretStr = SecretStr("")

    # Runtime
    log_level: str = "INFO"
    log_dir: Path = REPO_ROOT / "logs"
    request_timeout_s: float = Field(default=60.0, gt=0)
    max_retries: int = Field(default=4, ge=0, le=10)
    enforce_id_checksum: bool = False
    backend_url: str = "http://localhost:8000"

    # Part 2 service
    chat_model: str = Field(default="gpt-4o", pattern="^(gpt-4o|gpt-4o-mini)$")
    max_concurrent_llm_calls: int = Field(default=16, ge=1)
    chat_request_timeout_s: float = Field(default=90.0, gt=0)

    def missing_azure_settings(self) -> list[str]:
        """Names of required Azure settings that are empty (values are never returned)."""
        required = {
            "AZURE_OPENAI_ENDPOINT": self.azure_openai_endpoint,
            "AZURE_OPENAI_API_KEY": self.azure_openai_api_key.get_secret_value(),
            "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT": self.azure_document_intelligence_endpoint,
            "AZURE_DOCUMENT_INTELLIGENCE_KEY": self.azure_document_intelligence_key.get_secret_value(),
        }
        return [name for name, value in required.items() if not value]


@lru_cache
def get_settings() -> Settings:
    return Settings()
