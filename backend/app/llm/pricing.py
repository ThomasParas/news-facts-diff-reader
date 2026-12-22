"""First-party API prices in USD per million tokens (input, output), checked December 2026.

A model missing from this table cannot be used for a paid run unless PRICE_INPUT_PER_MTOK and
PRICE_OUTPUT_PER_MTOK are set, because a cost cap means nothing if the cost is unknown.
"""

PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.0, 40.0),
    "claude-opus-5-6": (4.0, 20.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-6": (2.0, 10.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.0, 5.0),
}
