# backtest.py

import os
import sys
import json
import math
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

from strategy import (
    ema,
    momentum,
    realized_vol,
    trend_signal,
    asset_fraction,
    slice_plan,
    risk_action,
    MAX_ASSET_FRACTION,
    MAX_GROSS_EXPOSURE,
    STOP_LOSS_PCT,
    TAKE_PROFIT_PCT,
)

COINBASE_API = "https://api.exchange.coinbase.com"

def fetch_coinbase_candles(product_id, granularity=3600, hours=504):
    # 504 hours = 21 days
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=hours)
    
    # Coinbase pagination allows max 300 candles per request
    all_candles = []
    current_end = now
    
    while current_end > start:
        current_start = max(start, current_end - timedelta(hours=250))
        url = (
            f"{COINBASE_API}/products/{product_id}/candles?"
            f"start={current_start.isoformat()}&end={current_end.isoformat()}&granularity={granularity}"
        )
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "HarborLightsCrypto-Backtest/1.0"}
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                if not data:
                    break
                # Coinbase returns [time, low, high, open, close, volume]
                # Sort ascending by time
                data.sort(key=lambda x: x[0])
                all_candles.extend(data)
                current_end = datetime.fromtimestamp(data[0][0], tz=timezone.utc)
        except Exception as e:
            print(f"Warning: failed fetching {product_id} candles: {e}", file=sys.stderr)
            break
        # Sleep briefly to be nice to public API
        if len(all_candles) >= hours:
            break
            
    # Deduplicate and sort by time
    seen = set()
    unique_candles = []
    for c in all_candles:
        if c[0] not in seen:
            seen.add(c[0])
            unique_candles.append(c)
    unique_candles.sort(key=lambda x: x[0])
    return unique_candles

def run_backtest():
    symbols = ["BTC-USD", "ETH-USD", "SOL-USD"]
    candles_map = {}
    for sym in symbols:
        raw = fetch_coinbase_candles(sym, granularity=3600, hours=504)
        # Convert to list of dicts expected by trend_signal
        # strategy expects candles sorted chronologically with key 'close' (or list of closes depending on implementation)
        # Wait, strategy.py trend_signal takes candles as iterable or list of dicts with 'close', 'high', 'low' etc. or list of numbers?
        # Let's check typical structure: dict with 'close', 'high', 'low', 'time' or similar. We will standardise to dict.
        formatted = []
        for c in raw:
            # c: [time, low, high, open, close, volume]
            formatted.append({
                "time": c[0],
                "low": c[1],
                "high": c[2],
                "open": c[3],
                "close": c[4],
                "volume": c[5]
            })
        candles_map[sym] = formatted

    # Find common time intersection or run hour by hour over union of timestamps
    all_times = sorted(list(set(c["time"] for sym in symbols for c in candles_map[sym])))
    if not all_times:
        print(json.dumps({"error": "No candle data fetched"}))
        return

    # Simulation state
    cash = 100000.0
    positions = {sym: {"qty": 0.0, "entry_price": 0.0} for sym in symbols}
    peak_equity = 100000.0
    
    equity_curve = []
    daily_returns = []
    fills_count = 0
    fee_rate = 0.0005 # 0.05% fee per fill
    
    # Map timestamp to index for each symbol for fast lookup
    price_lookups = {}
    for sym in symbols:
        price_lookups[sym] = {c["time"]: c for c in candles_map[sym]}

    # Track daily performance for MPPM
    last_day = None
    day_start_equity = cash

    # We need enough history for indicators, start after say 50 hours
    start_idx = 50
    if len(all_times) <= start_idx:
        start_idx = 0

    cooldowns = {sym: 0 for sym in symbols}

    for idx in range(start_idx, len(all_times)):
        t = all_times[idx]
        current_dt = datetime.fromtimestamp(t, tz=timezone.utc)
        current_day = current_dt.date()

        if last_day is None:
            last_day = current_day

        if current_day != last_day:
            # End of day daily return
            eq_today = cash
            for sym in symbols:
                p = positions[sym]
                if p["qty"] > 0:
                    lookup = price_lookups[sym]
                    if t in lookup:
                        eq_today += p["qty"] * lookup[t]["close"]
            daily_ret = (eq_today - day_start_equity) / day_start_equity if day_start_equity > 0 else 0.0
            daily_returns.append(daily_ret)
            day_start_equity = eq_today
            last_day = current_day

        # Update cooldowns
        for sym in symbols:
            if cooldowns[sym] > 0:
                cooldowns[sym] -= 1

        # Get current prices and slice history up to current time index
        current_closes = {}
        active_candles_subset = {}
        for sym in symbols:
            lookup = price_lookups[sym]
            # build subset up to current t
            subset = [price_lookups[sym][pt] for pt in all_times[:idx+1] if pt in price_lookups[sym]]
            active_candles_subset[sym] = subset
            if t in lookup:
                current_closes[sym] = lookup[t]["close"]

        if len(current_closes) < len(symbols):
            continue

        # Calculate total equity
        total_equity = cash
        for sym in symbols:
            p = positions[sym]
            if p["qty"] > 0:
                total_equity += p["qty"] * current_closes[sym]

        if total_equity > peak_equity:
            peak_equity = total_equity
        drawdown = (peak_equity - total_equity) / peak_equity if peak_equity > 0 else 0.0

        # Check risk actions first (stops / trims)
        for sym in symbols:
            p = positions[sym]
            if p["qty"] > 0:
                mark = current_closes[sym]
                action = risk_action(p["entry_price"], mark, STOP_LOSS_PCT, TAKE_PROFIT_PCT)
                if action == 'stop':
                    proceed_amt = p["qty"] * mark * (1.0 - fee_rate)
                    cash += proceed_amt
                    positions[sym] = {"qty": 0.0, "entry_price": 0.0}
                    cooldowns[sym] = 24
                    fills_count += 1
                elif action == 'trim':
                    sell_qty = p["qty"] * 0.5
                    proceed_amt = sell_qty * mark * (1.0 - fee_rate)
                    cash += proceed_amt
                    positions[sym]["qty"] -= sell_qty
                    fills_count += 1

        # Compute targets
        targets = {}
        for sym in symbols:
            sub = active_candles_subset[sym]
            if len(sub) < 48:
                targets[sym] = 0.0
                continue
            sig = trend_signal(sub)
            if cooldowns[sym] > 0:
                frac = 0.0
            else:
                frac = asset_fraction(sig, drawdown)
            targets[sym] = frac * total_equity

        # Rebalance towards targets hourly (approximating slicing)
        for sym in symbols:
            mark = current_closes[sym]
            cur_val = positions[sym]["qty"] * mark
            target_val = targets[sym]
            diff = target_val - cur_val
            
            if abs(diff) < 10.0: # Minimum threshold to avoid dust trading
                continue

            if diff > 0:
                # Buy
                cost = diff * (1.0 + fee_rate)
                if cash >= cost:
                    cash -= cost
                    added_qty = diff / mark
                    old_qty = positions[sym]["qty"]
                    old_entry = positions[sym]["entry_price"]
                    new_qty = old_qty + added_qty
                    if new_qty > 0:
                        new_entry = ((old_qty * old_entry) + (added_qty * mark)) / new_qty
                    else:
                        new_entry = mark
                    positions[sym] = {"qty": new_qty, "entry_price": new_entry}
                    fills_count += 1
            else:
                # Sell
                sell_val = abs(diff)
                sell_qty = sell_val / mark
                if positions[sym]["qty"] >= sell_qty:
                    proceeds = sell_val * (1.0 - fee_rate)
                    cash += proceeds
                    positions[sym]["qty"] -= sell_qty
                    if positions[sym]["qty"] <= 1e-8:
                        positions[sym] = {"qty": 0.0, "entry_price": 0.0}
                    fills_count += 1

        equity_curve.append(total_equity)

    # Final metrics calculation
    final_equity = cash
    for sym in symbols:
        p = positions[sym]
        if p["qty"] > 0:
            final_equity += p["qty"] * current_closes[sym]

    total_return_pct = ((final_equity - 100000.0) / 100000.0) * 100.0
    
    max_dd_pct = 0.0
    peak = 100000.0
    for eq in equity_curve:
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak if peak > 0 else 0.0
        if dd > max_dd_pct:
            max_dd_pct = dd
    max_dd_pct *= 100.0

    # MPPM estimate with gamma = 10
    # Scoring rule: annualized MPPM with gamma=10 over splits. 
    # MPPM approx = mean(daily_returns) * 365 - 0.5 * gamma * var(daily_returns) * 365
    gamma = 10.0
    periods_per_year = 365
    if len(daily_returns) > 1:
        mean_ret = sum(daily_returns) / len(daily_returns)
        var_ret = sum((r - mean_ret) ** 2 for r in daily_returns) / (len(daily_returns) - 1)
        mppm_est = (mean_ret * periods_per_year) - (0.5 * gamma * var_ret * periods_per_year)
    else:
        mppm_est = 0.0

    results = {
        "total_return_pct": round(total_return_pct, 4),
        "max_drawdown_pct": round(max_dd_pct, 4),
        "fills": fills_count,
        "mppm_gamma10_estimate": round(mppm_est, 4)
    }
    print(json.dumps(results, indent=2))

if __name__ == "__main__":
    run_backtest()
