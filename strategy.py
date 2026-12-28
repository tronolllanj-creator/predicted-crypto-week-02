import math
from typing import List, Dict, Any

# Named constants for caps, thresholds, and parameters
MAX_ASSET_FRACTION = 0.025
MAX_GROSS_EXPOSURE = 0.075
STOP_PCT = 0.03
TRIM_PCT = 0.045
FAST_PERIOD = 12
SLOW_PERIOD = 48
MOMENTUM_LOOKBACK = 12
MIN_ORDER_NOTIONAL = 25.0
VOL_HIGH_THRESHOLD = 0.05
GROSS_EXPOSURE_CAP = MAX_GROSS_EXPOSURE  # Alias for maximum gross exposure (7.5%)
STOP_LOSS_PCT = STOP_PCT                    # Alias for stop loss percentage (3%)
TAKE_PROFIT_PCT = TRIM_PCT                  # Alias for take profit / trim percentage (4.5%)
COOLDOWN_HOURS = 24                         # Cooldown period in hours between trades


def ema(values: List[float], period: int) -> List[float]:
    """Compute exponential moving average over a sequence of values."""
    if not values:
        return []
    out = []
    multiplier = 2.0 / (period + 1.0)
    current_ema = values[0]
    out.append(current_ema)
    for val in values[1:]:
        current_ema = (val - current_ema) * multiplier + current_ema
        out.append(current_ema)
    return out


def momentum(closes: List[float], lookback: int) -> List[float]:
    """Compute momentum as the difference between current close and close lookback periods ago."""
    out = []
    for i, close in enumerate(closes):
        if i < lookback:
            out.append(0.0)
        else:
            out.append(close - closes[i - lookback])
    return out


def realized_vol(closes: List[float], window: int = 24) -> float:
    """Compute realized volatility as the standard deviation of logarithmic returns over a window."""
    if len(closes) < 2:
        return 0.0
    recent = closes[-window:] if len(closes) >= window else closes
    log_returns = []
    for i in range(1, len(recent)):
        prev = recent[i - 1]
        curr = recent[i]
        if prev > 0 and curr > 0:
            log_returns.append(math.log(curr / prev))
        else:
            log_returns.append(0.0)
    if not log_returns:
        return 0.0
    mean_ret = sum(log_returns) / len(log_returns)
    variance = sum((r - mean_ret) ** 2 for r in log_returns) / len(log_returns)
    return math.sqrt(variance)


def trend_signal(candles: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute trend signal from candles.
    Returns a dict with direction (+1 long, 0 flat), strength (0..1),
    fast and slow EMA, momentum, and volatility.
    """
    if not candles:
        return {
            "direction": 0,
            "strength": 0.0,
            "fast_ema": 0.0,
            "slow_ema": 0.0,
            "momentum": 0.0,
            "volatility": 0.0,
        }

    closes = [float(c.get("close", c.get("c", 0.0))) for c in candles]
    fast_list = ema(closes, FAST_PERIOD)
    slow_list = ema(closes, SLOW_PERIOD)
    mom_list = momentum(closes, MOMENTUM_LOOKBACK)

    f_val = fast_list[-1] if fast_list else closes[-1]
    s_val = slow_list[-1] if slow_list else closes[-1]
    m_val = mom_list[-1] if mom_list else 0.0
    vol = realized_vol(closes)

    # Trend rule: fast EMA above slow EMA and momentum positive means long, otherwise flat
    direction = 1 if (f_val > s_val and m_val > 0) else 0

    # Strength from the EMA gap normalized by volatility, clamped to 0..1
    if vol > 0:
        gap = abs(f_val - s_val) / f_val
        strength = min(1.0, max(0.0, gap / (vol * math.sqrt(FAST_PERIOD))))
    else:
        strength = 1.0 if direction == 1 else 0.0

    if direction == 0:
        strength = 0.0

    return {
        "direction": direction,
        "strength": float(strength),
        "fast_ema": float(f_val),
        "slow_ema": float(s_val),
        "momentum": float(m_val),
        "volatility": float(vol),
    }


def asset_fraction(signal: Dict[str, Any], drawdown: float) -> float:
    """
    Compute target asset fraction of equity based on signal and drawdown.
    Capped at MAX_ASSET_FRACTION, zero when flat, scaled down for high volatility and drawdown.
    """
    direction = signal.get("direction", 0)
    if direction <= 0:
        return 0.0

    strength = signal.get("strength", 0.0)
    vol = signal.get("volatility", 0.0)

    base = MAX_ASSET_FRACTION * strength

    # Scale down when realized volatility is high
    if vol > VOL_HIGH_THRESHOLD:
        vol_scale = max(0.2, VOL_HIGH_THRESHOLD / vol)
        base *= vol_scale

    # Scale down when account is in drawdown (drawdown expected as positive fraction e.g. 0.05 for 5%)
    dd_scale = max(0.1, 1.0 - max(0.0, drawdown) * 5.0)
    base *= dd_scale

    return float(min(MAX_ASSET_FRACTION, max(0.0, base)))


def slice_plan(target_qty: float, slices: int) -> List[str]:
    """Split target quantity into near-equal decimal-string quantities that sum to the target."""
    if slices <= 0 or abs(target_qty) < 1e-12:
        return []

    # Decide number of slices based on absolute target or enforce minimum slices
    actual_slices = max(1, slices)
    slice_val = target_qty / actual_slices

    out = []
    allocated = 0.0
    for i in range(actual_slices):
        if i == actual_slices - 1:
            rem = target_qty - allocated
            out.append(f"{rem:.8f}")
        else:
            out.append(f"{slice_val:.8f}")
            allocated += slice_val
    return out


def risk_action(entry_price: float, mark_price: float, stop_pct: float = STOP_PCT, take_pct: float = TRIM_PCT) -> str:
    """Evaluate risk action: return 'hold', 'stop' or 'trim'."""
    if entry_price <= 0:
        return "hold"

    pnl_pct = (mark_price - entry_price) / entry_price
    if pnl_pct <= -abs(stop_pct):
        return "stop"
    if pnl_pct >= abs(take_pct):
        return "trim"
    return "hold"
