import json
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

from app.analysis.schemas import ClusterAnalysisOutput
from app.config import Settings
from app.llm.base import BudgetExceeded, CostGuard, LLMError, LLMProvider, LLMRequest, LLMResult, ProviderConfigError
from app.llm.providers import AnthropicProvider, MockProvider, OllamaProvider, OpenAIProvider, make_provider

VALID = {
    "neutral_headline": "h", "neutral_summary": "s", "shared_facts": [],
    "disputed_or_single_source_claims": [], "outlet_framings": [],
}
REQ = LLMRequest(system="sys", user="user", output_model=ClusterAnalysisOutput)


def anthropic_reply(stop_reason="end_turn", text=json.dumps(VALID)):
    return SimpleNamespace(
        stop_reason=stop_reason, stop_details=None, model="claude-opus-5-6",
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=1000, output_tokens=500,
                              cache_creation_input_tokens=0, cache_read_input_tokens=0),
    )


class FakeAnthropic:
    def __init__(self, reply):
        self.calls = []
        self.messages = SimpleNamespace(create=lambda **kw: (self.calls.append(kw), reply)[1])


def test_anthropic_parses_output_and_prices_the_call():
    fake = FakeAnthropic(anthropic_reply())
    result = AnthropicProvider("claude-opus-5-6", client=fake).generate(REQ)
    assert result.output.neutral_headline == "h"
    assert result.cost_usd == pytest.approx(1000 * 4e-6 + 500 * 20e-6)
    assert fake.calls[0]["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in fake.calls[0]  # rejected by current models


@pytest.mark.parametrize("stop_reason,kind", [
    ("refusal", "refusal"), ("max_tokens", "truncated"), ("schema_enforcement_failed", "schema")])
def test_anthropic_unusable_stops_raise_but_keep_the_bill(stop_reason, kind):
    provider = AnthropicProvider("claude-opus-5-6", client=FakeAnthropic(anthropic_reply(stop_reason, '{"neu')))
    with pytest.raises(LLMError) as err:
        provider.generate(REQ)
    assert err.value.kind == kind
    assert err.value.cost_usd > 0


def test_anthropic_invalid_json_is_a_schema_error_with_cost():
    provider = AnthropicProvider("claude-opus-5-6", client=FakeAnthropic(anthropic_reply(text='{"nope": 1}')))
    with pytest.raises(LLMError) as err:
        provider.generate(REQ)
    assert err.value.kind == "schema" and err.value.cost_usd > 0


def test_openai_parses_output():
    parsed = ClusterAnalysisOutput(**VALID)
    reply = SimpleNamespace(output_parsed=parsed, status="completed", model="m", incomplete_details=None,
                            usage=SimpleNamespace(input_tokens=10, output_tokens=5))
    client = SimpleNamespace(responses=SimpleNamespace(parse=lambda **kw: reply))
    result = OpenAIProvider("some-model", client=client, prices=(1.0, 2.0)).generate(REQ)
    assert result.output is parsed
    assert result.cost_usd == pytest.approx(10e-6 + 10e-6)


def test_openai_without_parsed_output_is_an_error():
    reply = SimpleNamespace(output_parsed=None, status="completed", model="m", incomplete_details=None,
                            usage=SimpleNamespace(input_tokens=10, output_tokens=5))
    client = SimpleNamespace(responses=SimpleNamespace(parse=lambda **kw: reply))
    with pytest.raises(LLMError):
        OpenAIProvider("some-model", client=client, prices=(1.0, 2.0)).generate(REQ)


def ollama(handler):
    return OllamaProvider("llama3.1", client=httpx.Client(transport=httpx.MockTransport(handler), base_url="http://ollama"))


def test_ollama_sends_schema_and_is_free():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        names = sorted(seen["format"]["properties"])  # Ollama writes fields in alphabetical order
        answer = {name: VALID[name.split("_", 1)[1]] for name in names}
        return httpx.Response(200, json={"message": {"content": json.dumps(answer)}, "done_reason": "stop",
                                         "prompt_eval_count": 7, "eval_count": 3})
    result = ollama(handler).generate(REQ)
    order = [n.split("_", 1)[1] for n in sorted(seen["format"]["properties"])]
    assert order == ["shared_facts", "disputed_or_single_source_claims", "outlet_framings", "neutral_headline", "neutral_summary"]
    assert set(seen["format"]["required"]) == set(seen["format"]["properties"])
    claims = next(v for k, v in seen["format"]["properties"].items() if k.endswith("claims"))
    assert claims["maxItems"] == 6 and claims["items"]["maxLength"] == 300  # small models ramble
    assert seen["format"]["properties"]["1_shared_facts"]["minItems"] == 2  # or it may skip the question
    assert result.output == ClusterAnalysisOutput(**VALID)
    assert (result.cost_usd, result.input_tokens) == (0, 7)


def test_ollama_leaves_other_schemas_alone():
    class Verdict(BaseModel):
        same: bool

    reply = httpx.Response(200, json={"message": {"content": '{"same": true}'}, "done_reason": "stop"})
    assert ollama(lambda r: reply).generate(replace(REQ, output_model=Verdict)).output.same


def test_ollama_uses_no_thinking_and_only_the_memory_a_story_needs():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": json.dumps(VALID)}, "done_reason": "stop"})
    for body in ("short", "x" * 60_000):
        ollama(handler).generate(replace(REQ, user=body))
    assert all(s["think"] is False for s in seen)
    small, large = (s["options"]["num_ctx"] for s in seen)
    assert small == 16_384 < large
    assert large >= 60_000 / 2.5 + seen[1]["options"]["num_predict"]


def test_ollama_refuses_a_story_it_would_silently_cut():
    with pytest.raises(LLMError, match="too long"):
        ollama(lambda r: httpx.Response(500)).generate(replace(REQ, user="x" * 400_000))


def test_ollama_not_running_is_a_clear_error():
    def handler(request):
        raise httpx.ConnectError("refused")
    with pytest.raises(LLMError, match="Ollama"):
        ollama(handler).generate(REQ)


# --- choosing a provider -----------------------------------------------------

def test_default_provider_is_the_free_mock():
    assert isinstance(make_provider(Settings()), MockProvider)


@pytest.mark.parametrize("name", ["anthropic", "openai"])
def test_paid_providers_are_locked_by_default(name):
    with pytest.raises(ProviderConfigError, match="ALLOW_PAID_API_RUNS"):
        make_provider(Settings(), name)


def test_unknown_provider_is_rejected():
    with pytest.raises(ProviderConfigError):
        make_provider(Settings(), "nope")


# --- budget ------------------------------------------------------------------

class PaidStub(LLMProvider):
    name, paid = "stub", True

    def __init__(self, cost=0.10, prices=(1.0, 10.0), error=None):
        super().__init__("stub-1", prices)
        self.per_call, self.error, self.limits = cost, error, []

    def generate(self, request):
        self.limits.append(request.max_output_tokens)
        if self.error:
            raise self.error
        return LLMResult(ClusterAnalysisOutput(**VALID), 1, 1, 1.0, self.per_call, self.model)


def test_paid_provider_needs_a_cap():
    with pytest.raises(ProviderConfigError, match="cap"):
        CostGuard(PaidStub(), None)


def test_paid_provider_without_known_prices_cannot_be_capped():
    with pytest.raises(ProviderConfigError, match="price"):
        CostGuard(PaidStub(prices=None), 1.0)


def test_guard_stops_before_the_call_that_could_exceed_the_cap():
    provider = PaidStub(cost=0.10)
    guard = CostGuard(provider, 0.25)
    guard.generate(REQ)
    guard.generate(REQ)
    with pytest.raises(BudgetExceeded):
        for _ in range(5):
            guard.generate(REQ)
    assert guard.spent_usd <= 0.25


def test_guard_limits_output_tokens_to_what_is_left():
    provider = PaidStub(cost=0.0)
    CostGuard(provider, 0.06).generate(REQ)
    assert provider.limits[0] * 10e-6 <= 0.06


def test_failed_calls_still_count_against_the_cap():
    guard = CostGuard(PaidStub(error=LLMError("x", kind="refusal", cost_usd=0.2)), 1.0)
    with pytest.raises(LLMError):
        guard.generate(REQ)
    assert guard.spent_usd == pytest.approx(0.2)


def test_failed_call_with_unknown_cost_is_charged_at_the_worst_case():
    guard = CostGuard(PaidStub(error=LLMError("x", kind="schema", cost_usd=None)), 1.0)
    with pytest.raises(LLMError):
        guard.generate(REQ)
    assert guard.spent_usd > 0.1


def test_free_provider_needs_no_cap():
    CostGuard(MockProvider(), None)
