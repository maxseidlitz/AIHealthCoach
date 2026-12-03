"""Rounding shared by the analytics."""

from decimal import ROUND_HALF_UP, Decimal


def round_half_up(value: float, ndigits: int = 0) -> float:
    """Round half away from zero to ``ndigits`` decimals (``0.25`` → ``0.3``).

    Python's ``round`` uses banker's rounding and suffers from binary float
    representation (``round(0.25, 1) == 0.2``). The value is converted via its
    shortest ``repr`` so ``0.25`` is treated as exactly 0.25. For non-negative
    values this matches ``Math.round`` in the prototype (docs/prototype/index.html).
    """
    quantum = Decimal(1).scaleb(-ndigits)
    return float(Decimal(repr(value)).quantize(quantum, rounding=ROUND_HALF_UP))
