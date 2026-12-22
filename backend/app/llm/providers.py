from __future__ import annotations

import time
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from app.config import Settings

from .base import LLMError, LLMProvider, LLMRequest, LLMResult, ProviderConfigError, estimate_input_tokens
from .mock import MockProvider
from .pricing import PRICES

__all__ = ["AnthropicProvider", "MockProvider", "OllamaProvider", "OpenAIProvider", "make_provider"]


def _missing_package(name: str) -> ProviderConfigError:
    return ProviderConfigError(f"The {name} package is not installed. Run: uv sync --extra {name}")


class AnthropicProvider(LLMProvider):
    """Claude through the Messages API with structured outputs.

    Server-side model fallbacks are left off on purpose: an eval that quietly scored a different
    model after a refusal would be wrong, so a refusal is reported as a failed call instead.
    """

    name = "anthropic"
    paid = True

    def __init__(self, model: str, *, api_key: str | None = None, effort: str | None = None, prices=None, client: Any = None):
        super().__init__(model, prices or PRICES.get(model))
        self._api_key, self._effort, self._client = api_key, effort, client

    def generate(self, request: LLMRequest) -> LLMResult:
        try:
            import anthropic
        except ImportError as err:
            raise _missing_package("anthropic") from err
        if self._client is None:
            # Without a key the SDK looks for one in the environment, then an `ant auth login` profile.
            self._client = anthropic.Anthropic(api_key=self._api_key) if self._api_key else anthropic.Anthropic()
        output_config: dict[str, Any] = {
            "format": {"type": "json_schema", "schema": anthropic.transform_schema(request.output_model)}
        }
        if self._effort:
            output_config["effort"] = self._effort
        started = time.perf_counter()
        try:
            reply = self._client.messages.create(
                model=self.model,
                max_tokens=request.max_output_tokens,
                system=request.system,
                messages=[{"role": "user", "content": request.user}],
                output_config=output_config,
            )
        except anthropic.AuthenticationError as err:
            raise LLMError("Anthropic rejected the credentials.", kind="api") from err
        except anthropic.NotFoundError as err:
            raise LLMError(f"Anthropic has no model named {self.model!r}.", kind="api") from err
        except anthropic.RateLimitError as err:
            raise LLMError("Anthropic rate limit reached. Try again later.", kind="api") from err
        except anthropic.APIStatusError as err:
            raise LLMError(f"Anthropic returned {err.status_code}: {err.message}", kind="api") from err
        except anthropic.APIConnectionError as err:  # includes timeouts, which may still be billed
            raise LLMError("Could not reach Anthropic.", kind="api", cost_usd=None) from err

        usage = reply.usage
        input_tokens = usage.input_tokens + (usage.cache_creation_input_tokens or 0) + (usage.cache_read_input_tokens or 0)
        cost = self.cost(input_tokens, usage.output_tokens)
        if reply.stop_reason != "end_turn":
            kind = {"refusal": "refusal", "max_tokens": "truncated"}.get(reply.stop_reason, "schema")
            raise LLMError(f"No usable output: {reply.stop_reason}", kind=kind, cost_usd=cost)
        text = next((b.text for b in reversed(reply.content) if b.type == "text"), "")
        return LLMResult(_validate(request, text, cost), input_tokens, usage.output_tokens,
                         (time.perf_counter() - started) * 1000, cost, reply.model)


class OpenAIProvider(LLMProvider):
    name = "openai"
    paid = True

    def __init__(self, model: str, *, api_key: str | None = None, effort: str | None = None, prices=None, client: Any = None):
        super().__init__(model, prices or PRICES.get(model))
        self._api_key, self._effort, self._client = api_key, effort, client

    def generate(self, request: LLMRequest) -> LLMResult:
        try:
            import openai
        except ImportError as err:
            raise _missing_package("openai") from err
        if self._client is None:
            self._client = openai.OpenAI(api_key=self._api_key) if self._api_key else openai.OpenAI()
        extra = {"reasoning": {"effort": self._effort}} if self._effort else {}
        started = time.perf_counter()
        try:
            reply = self._client.responses.parse(
                model=self.model,
                instructions=request.system,
                input=request.user,
                text_format=request.output_model,
                max_output_tokens=request.max_output_tokens,
                **extra,
            )
        except ValidationError as err:  # billed, but the SDK does not hand back the usage
            raise LLMError("OpenAI output did not match the schema.", kind="schema", cost_usd=None) from err
        except openai.APIStatusError as err:
            raise LLMError(f"OpenAI returned {err.status_code}: {err.message}", kind="api") from err
        except openai.APIConnectionError as err:
            raise LLMError("Could not reach OpenAI.", kind="api", cost_usd=None) from err

        cost = self.cost(reply.usage.input_tokens, reply.usage.output_tokens) if reply.usage else None
        if reply.output_parsed is None or reply.status != "completed":
            kind = "truncated" if reply.status == "incomplete" else "refusal"
            raise LLMError(f"No usable output: {reply.status}", kind=kind, cost_usd=cost)
        return LLMResult(reply.output_parsed, reply.usage.input_tokens, reply.usage.output_tokens,
                         (time.perf_counter() - started) * 1000, cost, reply.model)


OLLAMA_MAX_OUTPUT = 8_000
OLLAMA_CONTEXT_SIZES = (16_384, 32_768, 65_536)


# Ollama writes fields in alphabetical order. Numbering them makes the model settle the shared facts
# first, and write the headline and summary from them last.
_OLLAMA_FIELDS = {
    name: f"{i}_{name}" for i, name in enumerate(
        ("shared_facts", "disputed_or_single_source_claims", "outlet_framings", "neutral_headline", "neutral_summary"), 1)
}


def _ollama_schema(model: type[BaseModel]) -> dict:
    """The output schema with fields in a useful order and limits, because small models can ramble."""
    schema = model.model_json_schema()
    if set(schema.get("properties", {})) != set(_OLLAMA_FIELDS):
        return schema
    fields = schema["properties"]
    # Grouped articles always share something. Facts without real quotes are still thrown out later.
    fields["shared_facts"] |= {"minItems": 2, "maxItems": 8}
    fields["disputed_or_single_source_claims"] |= {"maxItems": 6, "items": {"type": "string", "maxLength": 300}}
    schema["$defs"]["EvidenceSpan"]["properties"]["verbatim_quote"]["maxLength"] = 300
    schema["$defs"]["OutletFraming"]["properties"]["loaded_terms"] |= {"maxItems": 10, "items": {"type": "string", "maxLength": 80}}
    schema["properties"] = {_OLLAMA_FIELDS[name]: spec for name, spec in fields.items()}
    schema["required"] = list(schema["properties"])
    return schema


def _original_fields(text: str) -> str:
    for name, numbered in _OLLAMA_FIELDS.items():
        text = text.replace(f'"{numbered}"', f'"{name}"', 1)
    return text


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, model: str, *, base_url: str = "http://localhost:11434", client: httpx.Client | None = None):
        super().__init__(model)
        self._client = client or httpx.Client(base_url=base_url, timeout=600)

    def generate(self, request: LLMRequest) -> LLMResult:
        started = time.perf_counter()
        max_output = min(request.max_output_tokens, OLLAMA_MAX_OUTPUT)
        needed = estimate_input_tokens(request) + max_output
        # Ollama silently drops text beyond its context window. A larger window needs more memory.
        context = next((size for size in OLLAMA_CONTEXT_SIZES if size >= needed), None)
        if context is None:
            raise LLMError("This story is too long for a local model.", kind="truncated")
        try:
            reply = self._client.post("/api/chat", json={
                "model": self.model,
                "messages": [{"role": "system", "content": request.system}, {"role": "user", "content": request.user}],
                "format": _ollama_schema(request.output_model),
                "stream": False,
                # The answer is checked against the articles anyway, and thinking takes minutes on a laptop.
                "think": False,
                "options": {"temperature": 0, "num_ctx": context, "num_predict": max_output},
            })
            reply.raise_for_status()
        except httpx.HTTPStatusError as err:
            raise LLMError(f"Ollama returned {err.response.status_code}: {err.response.text[:200]}", kind="api") from err
        except httpx.HTTPError as err:
            raise LLMError("Could not reach Ollama. Is `ollama serve` running?", kind="api") from err
        data = reply.json()
        if data.get("done_reason") == "length":
            raise LLMError("Ollama output was cut off.", kind="truncated")
        return LLMResult(_validate(request, _original_fields(data["message"]["content"]), 0.0), data.get("prompt_eval_count", 0),
                         data.get("eval_count", 0), (time.perf_counter() - started) * 1000, 0.0, self.model)


def _validate(request: LLMRequest, text: str, cost: float):
    try:
        return request.output_model.model_validate_json(text)
    except ValidationError as err:
        raise LLMError(f"Output did not match the schema ({err.error_count()} problems).", kind="schema", cost_usd=cost) from err


DEFAULT_MODELS = {"anthropic": "claude-opus-5-6", "ollama": "llama3.1"}


def make_provider(settings: Settings, name: str | None = None, model: str | None = None, *, for_estimate: bool = False) -> LLMProvider:
    """Build a provider. Paid ones are refused unless the owner has opted in (or nothing will be sent)."""
    name = name or settings.llm_provider
    # LLM_MODEL belongs to LLM_PROVIDER; it makes no sense for a different one.
    model = model or (settings.llm_model if name == settings.llm_provider else None) or DEFAULT_MODELS.get(name)
    if name == "mock":
        return MockProvider()
    if name == "ollama":
        return OllamaProvider(model, base_url=settings.ollama_base_url)
    if name not in {"anthropic", "openai"}:
        raise ProviderConfigError(f"Unknown provider {name!r}. Use mock, anthropic, openai or ollama.")
    if not (settings.allow_paid_api_runs or for_estimate):
        raise ProviderConfigError(f"{name} bills your account. Set ALLOW_PAID_API_RUNS=true in .env to allow it.")
    if not model:
        raise ProviderConfigError(f"Choose a model for {name} with LLM_MODEL or --model.")
    override = (settings.price_input_per_mtok, settings.price_output_per_mtok)
    prices = override if None not in override else None
    cls, key = (AnthropicProvider, settings.anthropic_api_key) if name == "anthropic" else (OpenAIProvider, settings.openai_api_key)
    return cls(model, api_key=key.get_secret_value() if key else None, effort=settings.llm_effort, prices=prices)
