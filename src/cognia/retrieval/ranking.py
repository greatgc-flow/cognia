"""Pure rarity weights, floor and sort keys for lexical ranking."""

import math
from collections.abc import Sequence

from cognia.retrieval.lexical import UnitFacts


def weights(n: int, dfs: Sequence[int]) -> tuple[float, ...]:
    """BM25 idf per part; 0 when absent or found in half of the units or more."""
    return tuple(
        math.log(1 + (n - df + 0.5) / (df + 0.5)) if 0 < df and 2 * df < n else 0
        for df in dfs
    )


def floor(ws: Sequence[float], *, n: int | None = None, dfs: Sequence[int] | None = None) -> float | None:
    """Largest weight among informative parts, or None.

    With `n` and `dfs`, a part counts only when df <= n/4.
    """
    if n is not None and dfs is not None:
        ws = [w for w, df in zip(ws, dfs) if 4 * df <= n]
    positive = [w for w in ws if w > 0]
    return max(positive) if positive else None


def coverage(mask: int, ws: Sequence[float]) -> float:
    """Sum of the weights of the parts whose bit is set, in part order."""
    return sum(w for i, w in enumerate(ws) if mask >> i & 1)


def full_key(f: UnitFacts, source: tuple[str, ...]) -> tuple:
    return (-f.exact, f.length, source, f.anchor["start_byte"], f.unit_id)


def partial_key(f: UnitFacts, c: float, source: tuple[str, ...]) -> tuple:
    return (-c, -f.exact, f.length, source, f.anchor["start_byte"], f.unit_id)
