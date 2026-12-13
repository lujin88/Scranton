"""API list prices, for "what would this have cost at API prices" in the Report (Lu, 11-30).

USD per million tokens, standard tier, read from the two official pages on AS_OF. Nothing here is
estimated: a model that is not in the table has no price, and the Report says which ones.

  Claude: https://platform.claude.com/docs/en/about-claude/pricing   (Model pricing table)
  OpenAI: https://developers.openai.com/api/docs/pricing            (Standard tier, short context)

The team runs on flat-rate plans, so this is a comparison, never a bill.
"""
from __future__ import annotations

import re

AS_OF = "2026-11-30"
SOURCES = {"claude": "https://platform.claude.com/docs/en/about-claude/pricing",
           "codex": "https://developers.openai.com/api/docs/pricing"}

# model id -> (input, cache read, output, 5-minute cache write, 1-hour cache write)
# OpenAI's page lists no separate write price in the standard table: writes are priced as input.
_C = {
    "claude-fable-5-2": (8, 0.20, 40, 10, 16), "claude-mythos-5-2": (8, 0.20, 40, 10, 16),
    "claude-fable-5-1": (10, 0.25, 50, 12.5, 20), "claude-mythos-5-1": (10, 0.25, 50, 12.5, 20),
    "claude-fable-5": (10, 1, 50, 12.5, 20), "claude-mythos-5": (10, 1, 50, 12.5, 20),
    "claude-opus-5-5": (4, 0.20, 20, 5, 8),
    "claude-opus-5": (5, 0.50, 25, 6.25, 10), "claude-opus-4-8": (5, 0.50, 25, 6.25, 10),
    "claude-opus-4-7": (5, 0.50, 25, 6.25, 10), "claude-opus-4-6": (5, 0.50, 25, 6.25, 10),
    "claude-opus-4-5": (5, 0.50, 25, 6.25, 10),
    "claude-sonnet-5-5": (2, 0.10, 10, 2.5, 4), "claude-sonnet-5": (2, 0.20, 10, 2.5, 4),
    "claude-sonnet-4-6": (3, 0.30, 15, 3.75, 6), "claude-sonnet-4-5": (3, 0.30, 15, 3.75, 6),
    "claude-haiku-4-5": (1, 0.10, 5, 1.25, 2),
}
# Claude Haiku 5.5 is priced by prompt length: over 100,000 tokens in the prompt pays the higher row.
_HAIKU55 = {"short": (0.10, 0.01, 0.50, 0.125, 0.20), "long": (0.50, 0.05, 2.50, 0.625, 1.0)}
_O = {
    "gpt-6.3-astra": (8, 0.40, 40), "gpt-6.2-astra": (8, 0.40, 40), "gpt-6.2-sol": (2, 0.10, 10), "gpt-6-astra": (10, 1, 50),
    "gpt-6.1-sol": (2, 0.10, 10), "gpt-6.1-terra": (1, 0.05, 5), "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-6-sol": (2, 0.20, 10), "gpt-5.6-sol": (4, 0.40, 20), "gpt-5.6-terra": (2, 0.20, 12),
    "gpt-5.6-luna": (0.20, 0.02, 1.20), "gpt-5.5": (5, 0.50, 30), "gpt-5.4": (2.5, 0.25, 15),
    "gpt-5.4-mini": (0.75, 0.075, 4.5), "gpt-5.3-codex": (1.75, 0.175, 14), "gpt-5.2": (1.75, 0.175, 14),
    "gpt-5.1": (1.25, 0.125, 10), "gpt-5": (1.25, 0.125, 10),
}
# After the id: nothing, a date stamp, or a context tag ("[1m]"). "claude-opus-5-9" must not be
# priced as "claude-opus-5".
_TAIL = re.compile(r"^(?:-20\d{6}|-\d{4}-\d{2}-\d{2})?(?:\[[^\]]*\])?$")


def _norm(model: str) -> str:
    return str(model or "").strip().lower()


def known(model: str) -> str | None:
    """The table's id for this model, or None when there is no price on file."""
    m = _norm(model)
    if not m:
        return None
    best = None
    for key in (*_C, "claude-haiku-5-5", *_O):
        if m.startswith(key) and _TAIL.match(m[len(key):]) and (best is None or len(key) > len(best)):
            best = key
    return best


def cost(model: str, fresh: int, cached: int, out: int, write5: int = 0, write1h: int = 0) -> float | None:
    """USD for one reply. `fresh` is everything sent that was not a cache hit (writes included)."""
    key = known(model)
    if not key:
        return None
    if key == "claude-haiku-5-5":
        p = _HAIKU55["long" if fresh + cached > 100_000 else "short"]
    elif key in _C:
        p = _C[key]
    else:
        i, c, o = _O[key]
        p = (i, c, o, i, i)
    plain = max(0, fresh - write5 - write1h)
    return (plain * p[0] + cached * p[1] + out * p[2] + write5 * p[3] + write1h * p[4]) / 1_000_000
