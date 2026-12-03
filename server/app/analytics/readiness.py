"""Readiness score (brief §8). Coefficients live in one constant for later calibration."""

from dataclasses import dataclass

from app.analytics.rounding import round_half_up


@dataclass(frozen=True)
class ReadinessParams:
    base: float = 62.0
    hrv: float = 1.6
    sleep_ref: float = 7.4
    sleep: float = 9.0
    rhr: float = 2.0
    cal_free: float = 4.0
    cal: float = 2.5
    lo: int = 5
    hi: int = 99


READINESS = ReadinessParams()


def readiness(
    hrv: float | None,
    base_hrv: float | None,
    sleep_h: float | None,
    rhr: float | None,
    base_rhr: float | None,
    cal_h: float | None,
    params: ReadinessParams = READINESS,
) -> int | None:
    """``round(clamp(base + Δhrv·hrv + (sleep_h-ref)·sleep - Δrhr·rhr - max(0, cal_h-free)·cal))``.

    Returns ``None`` if hrv, sleep_h, rhr or one of the baselines is missing;
    a missing ``cal_h`` counts as 0. Rounds half up like ``Math.round`` in the
    prototype (``stats()`` in docs/prototype/index.html), not banker's rounding.
    """
    if hrv is None or base_hrv is None or sleep_h is None or rhr is None or base_rhr is None:
        return None
    cal = cal_h if cal_h is not None else 0.0
    raw = (
        params.base
        + (hrv - base_hrv) * params.hrv
        + (sleep_h - params.sleep_ref) * params.sleep
        - (rhr - base_rhr) * params.rhr
        - max(0.0, cal - params.cal_free) * params.cal
    )
    clamped = min(max(raw, float(params.lo)), float(params.hi))
    return int(round_half_up(clamped))
