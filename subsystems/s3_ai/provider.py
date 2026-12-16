"""LLM provider interface and its Ollama implementation. Swapping AI vendors means adding one class here."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

import ollama

from core.config import settings


@dataclass(frozen=True)
class ProviderStatus:
    """Result of a health check: whether the AI is usable and a message explaining why not."""

    ok: bool
    message: str


class LLMProvider(ABC):
    """Interface every AI provider must implement."""

    @abstractmethod
    def health(self) -> ProviderStatus:
        """Check that the AI service is reachable and the configured model is available."""


class OllamaProvider(LLMProvider):
    """Talks to a local Ollama server."""

    def __init__(self, host: str, model: str):
        """Create a client for the given Ollama host and model name."""
        self.model = model
        self.client = ollama.Client(host=host)

    def health(self) -> ProviderStatus:
        """Check that Ollama is running and the configured model has been downloaded."""
        try:
            installed = [m.model for m in self.client.list().models]
        except Exception:  # Connection refused, timeout, etc.
            return ProviderStatus(False, "Cannot reach Ollama. Start the Ollama app and try again.")
        if self.model not in installed:
            return ProviderStatus(
                False, f"Model '{self.model}' is not downloaded. Run: ollama pull {self.model}"
            )
        return ProviderStatus(True, f"Ollama is running with {self.model}.")


def get_provider() -> LLMProvider:
    """Return the provider configured in .env (currently always Ollama)."""
    return OllamaProvider(settings.ollama_host, settings.model_name)
