"""LLM provider interface and its Ollama implementation. Swapping AI vendors means adding one class here."""

import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx
import ollama

from core.config import settings
from core.errors import AIResponseError, AIUnavailableError

# Keep the model loaded in GPU memory between requests so replies start quickly.
KEEP_ALIVE = "30m"
# Mild penalty against repeating the same tokens; small models sometimes loop until Ollama aborts them.
REPEAT_PENALTY = 1.1
# Text in Ollama's error when it aborts a looping answer; such answers are worth one retry.
REPEAT_ABORT_MARKER = "repeat limit"

# Upper limit on tokens for JSON answers. Small models occasionally get stuck emitting
# whitespace inside JSON; this makes such a run fail fast so it can be retried.
JSON_MAX_TOKENS = 1024

Message = dict[str, str]  # {"role": "system" | "user" | "assistant", "content": "..."}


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

    @abstractmethod
    def stream_text(self, messages: list[Message], temperature: float, max_tokens: int | None = None) -> AsyncIterator[str]:
        """Stream a plain-text answer piece by piece, stopping after max_tokens if given."""

    @abstractmethod
    async def chat_json(self, messages: list[Message], schema: dict, temperature: float) -> dict:
        """Return an answer that follows the given JSON schema, parsed into a dict."""


class OllamaProvider(LLMProvider):
    """Talks to a local Ollama server."""

    def __init__(self, host: str, model: str, num_ctx: int, timeout: int):
        """Create sync and async clients for the given Ollama host and model."""
        self.model = model
        self.num_ctx = num_ctx
        self.client = ollama.Client(host=host, timeout=10)
        self.async_client = ollama.AsyncClient(host=host, timeout=timeout)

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

    def _options(self, temperature: float) -> dict:
        """Build the model options sent with every request."""
        return {"temperature": temperature, "num_ctx": self.num_ctx, "repeat_penalty": REPEAT_PENALTY}

    def _translate_error(self, error: Exception) -> Exception:
        """Turn a low-level Ollama or network error into a Grimoire error with a clear message."""
        if isinstance(error, ollama.ResponseError):
            if error.status_code == 404:
                return AIUnavailableError(
                    f"Model '{self.model}' is not downloaded. Run: ollama pull {self.model}",
                    detail=str(error),
                )
            if REPEAT_ABORT_MARKER in str(error):
                return AIResponseError(
                    "The AI got stuck repeating itself. Please try again or rephrase the request.",
                    detail=str(error), retryable=True,
                )
            return AIResponseError("The AI model returned an error. Please try again.", detail=str(error))
        if isinstance(error, httpx.TimeoutException):
            return AIResponseError(
                "The AI took too long to respond. Try a shorter request or try again.", detail=str(error)
            )
        if isinstance(error, (ConnectionError, httpx.ConnectError)):
            return AIUnavailableError(
                "Cannot reach Ollama. Start the Ollama app and try again.", detail=str(error)
            )
        return AIResponseError("Something went wrong while talking to the AI.", detail=repr(error))

    async def stream_text(self, messages: list[Message], temperature: float, max_tokens: int | None = None) -> AsyncIterator[str]:
        """Stream a plain-text answer piece by piece, with thinking turned off for speed."""
        options = self._options(temperature)
        if max_tokens:
            options["num_predict"] = max_tokens
        received_any = False
        try:
            stream = await self.async_client.chat(
                model=self.model,
                messages=messages,
                stream=True,
                think=False,
                options=options,
                keep_alive=KEEP_ALIVE,
            )
            async for part in stream:
                text = part.message.content or ""
                if text:
                    received_any = True
                    yield text
        except Exception as error:
            raise self._translate_error(error) from error
        if not received_any:
            raise AIResponseError("The AI returned an empty response. Please try again.")

    async def chat_json(self, messages: list[Message], schema: dict, temperature: float) -> dict:
        """Ask for an answer constrained to a JSON schema and parse it."""
        try:
            response = await self.async_client.chat(
                model=self.model,
                messages=messages,
                format=schema,
                think=False,
                options={**self._options(temperature), "num_predict": JSON_MAX_TOKENS},
                keep_alive=KEEP_ALIVE,
            )
        except Exception as error:
            raise self._translate_error(error) from error
        content = (response.message.content or "").strip()
        if not content:
            raise AIResponseError("The AI returned an empty response. Please try again.")
        try:
            return json.loads(content)
        except json.JSONDecodeError as error:
            raise AIResponseError(
                "The AI returned an answer in the wrong format. Please try again.", detail=content[:500]
            ) from error


def get_provider() -> LLMProvider:
    """Return the provider configured in .env (currently always Ollama)."""
    return OllamaProvider(
        settings.ollama_host, settings.model_name, settings.ollama_num_ctx, settings.ollama_timeout
    )
