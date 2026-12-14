"""USD per million tokens, from the packaged `usage_prices.toml`, and the cost of one deduped message row."""

from __future__ import annotations

import tomllib
from functools import cache
from importlib.resources import files
from typing import Any

from kit_cli.errors import KitError

PRICES_FILE = "usage_prices.toml"
Row = list[Any]  # [message id, epoch s, model, input, cache write 5m, cache write 1h, cache read, output, advisor iterations, (project)]


@cache
def table() -> dict[str, Any]:
    return tomllib.loads(files("kit_cli").joinpath(PRICES_FILE).read_text(encoding="utf-8"))


def price(model: str, prompt: int = 0) -> list[float]:
    """USD per M tokens (input, cache write 5m, cache write 1h, cache read, output); Haiku pays its higher row over the long-prompt size."""
    t = table()
    if model not in t["models"]:
        raise KitError(f"UNKNOWN MODEL {model}: add its prices to kit_cli/{PRICES_FILE}")
    if prompt > t["notes"]["haiku_long_prompt_tokens"] and f"{model}-over-100k" in t["models"]:
        return list(t["models"][f"{model}-over-100k"])
    return list(t["models"][model])


def cost(row: Row) -> float:
    """USD of one deduped message, advisor iterations included (priced fresh input and output of their own model)."""
    _, _, model, i, c5, c1, cr, out, adv, *_ = row
    p = price(model, i + c5 + c1 + cr)
    usd = i * p[0] + c5 * p[1] + c1 * p[2] + cr * p[3] + out * p[4]
    for m, a_in, a_out in adv:
        q = price(m, a_in)
        usd += a_in * q[0] + a_out * q[4]
    return float(usd / 1e6)
