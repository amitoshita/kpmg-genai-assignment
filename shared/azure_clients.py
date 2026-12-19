"""Factories for the Azure SDK clients.

Callers receive clients as arguments (dependency injection) instead of building them,
so tests can pass fakes and the FastAPI app can share one instance across requests.

SDK-level retries are disabled: `shared.retry.with_retry` owns retrying so every
attempt is logged with the same structure for both services.
"""

from dataclasses import dataclass

from azure.ai.documentintelligence.aio import DocumentIntelligenceClient
from azure.core.credentials import AzureKeyCredential
from openai import AsyncAzureOpenAI

from shared.config import Settings


@dataclass(frozen=True)
class Deployments:
    gpt4o: str
    gpt4o_mini: str
    embedding: str

    @classmethod
    def from_settings(cls, settings: Settings) -> "Deployments":
        return cls(
            gpt4o=settings.azure_openai_deployment_gpt4o,
            gpt4o_mini=settings.azure_openai_deployment_gpt4o_mini,
            embedding=settings.azure_openai_deployment_embedding,
        )


def make_openai_client(settings: Settings) -> AsyncAzureOpenAI:
    return AsyncAzureOpenAI(
        azure_endpoint=settings.azure_openai_endpoint,
        api_key=settings.azure_openai_api_key.get_secret_value(),
        api_version=settings.azure_openai_api_version,
        timeout=settings.request_timeout_s,
        max_retries=0,
    )


def make_document_intelligence_client(settings: Settings) -> DocumentIntelligenceClient:
    return DocumentIntelligenceClient(
        endpoint=settings.azure_document_intelligence_endpoint,
        credential=AzureKeyCredential(settings.azure_document_intelligence_key.get_secret_value()),
        retry_total=0,
    )
