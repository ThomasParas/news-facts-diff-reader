from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from typing import Any, Literal

from pydantic import BaseModel

MAX_OUTPUT_TOKENS = 16_000
MIN_OUTPUT_TOKENS = 4_000  # below this an analysis is likely to be cut off, so do not start one

ErrorKind = Literal["refusal", "truncated", "schema", "api"]


@dataclass(frozen=True)
class LLMRequest:
    system: str
    user: str
    output_model: type[BaseModel]
    max_output_tokens: int = MAX_OUTPUT_TOKENS
    # Only MockProvider reads this. Real providers see nothing but `system` and `user`.
    mock_context: Any = None


@dataclass
class LLMResult:
    output: Any
    input_tokens: int
    output_tokens: int
    latency_ms: float
    cost_usd: float
    model: str


class LLMError(Exception):
    """A call that produced no usable output. `cost_usd` is None if the bill is unknown."""

    def __init__(self, message: str, *, kind: ErrorKind, cost_usd: float | None = 0.0):
        super().__init__(message)
        self.kind = kind
        self.cost_usd = cost_usd


class ProviderConfigError(Exception):
    """The provider cannot be used as configured. Nothing was sent."""


class BudgetExceeded(Exception):
    """The next call could exceed the cost cap. It was not sent."""


class LLMProvider(ABC):
    name: str
    paid = False
    scripted = False

    def __init__(self, model: str, prices: tuple[float, float] | None = None):
        self.model = model
        self.prices = prices

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        if not self.prices:
            return 0.0
        return (input_tokens * self.prices[0] + output_tokens * self.prices[1]) / 1e6

    @abstractmethod
    def generate(self, request: LLMRequest) -> LLMResult: ...


def estimate_input_tokens(request: LLMRequest) -> int:
    """Deliberately high: about 2.5 characters per token, plus room for the output schema."""
    return int((len(request.system) + len(request.user)) / 2.5) + 1_500


class CostGuard:
    """Sends requests to a provider while keeping total spend under a hard cap.

    Before each call it works out how many output tokens the remaining budget can pay for and
    passes that on as the call's limit, so even the last call cannot run over.
    """

    def __init__(self, provider: LLMProvider, max_cost_usd: float | None):
        if provider.paid:
            if not max_cost_usd or max_cost_usd <= 0:
                raise ProviderConfigError("A paid provider needs a cost cap above zero.")
            if not provider.prices:
                raise ProviderConfigError(
                    f"No price is known for {provider.model!r}, so a cap cannot be enforced. "
                    "Set PRICE_INPUT_PER_MTOK and PRICE_OUTPUT_PER_MTOK."
                )
        self.provider = provider
        self.max_cost_usd = max_cost_usd
        self.spent_usd = 0.0
        self.calls = 0
        self._largest_call = 0.0

    def generate(self, request: LLMRequest) -> LLMResult:
        worst_case = 0.0
        if self.provider.paid:
            input_cost = self.provider.cost(estimate_input_tokens(request), 0)
            remaining = self.max_cost_usd - self.spent_usd
            affordable = int((remaining - input_cost) * 1e6 / self.provider.prices[1])
            limit = min(request.max_output_tokens, affordable)
            if limit < MIN_OUTPUT_TOKENS or remaining < self._largest_call:
                raise BudgetExceeded(f"Stopped at ${self.spent_usd:.4f} of the ${self.max_cost_usd:.2f} cap.")
            request = replace(request, max_output_tokens=limit)
            worst_case = input_cost + self.provider.cost(0, limit)
        self.calls += 1
        try:
            result = self.provider.generate(request)
        except LLMError as err:
            self._charge(worst_case if err.cost_usd is None else err.cost_usd)
            raise
        self._charge(result.cost_usd)
        return result

    def _charge(self, usd: float) -> None:
        self.spent_usd += usd
        self._largest_call = max(self._largest_call, usd)
