import os
import sys
import json
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_DOWN

from strategy import (
    trend_signal,
    asset_fraction,
    slice_plan,
    risk_action,
    MAX_ASSET_FRACTION,
    GROSS_EXPOSURE_CAP,
    STOP_LOSS_PCT,
    TAKE_PROFIT_PCT,
    COOLDOWN_HOURS,
    MIN_ORDER_NOTIONAL
)

STATE_FILE = 'bot_state.json'

def fetch_coinbase_candles(symbol, limit=72):
    url = f"https://api.exchange.coinbase.com/products/{symbol}/candles?granularity=3600"
    req = urllib.request.Request(url, headers={'User-Agent': 'HarborLightsBot/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            # Coinbase returns: [time, low, high, open, close, volume], newest first
            candles = []
            for row in sorted(data, key=lambda x: x[0]):
                candles.append({
                    'time': row[0],
                    'low': float(row[1]),
                    'high': float(row[2]),
                    'open': float(row[3]),
                    'close': float(row[4]),
                    'volume': float(row[5])
                })
            return candles
    except Exception as e:
        raise RuntimeError(f"Failed to fetch Coinbase candles for {symbol}: {e}")

def api_request(method, path, api_url, api_key, payload=None):
    url = f"{api_url.rstrip('/')}{path}"
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
        'User-Agent': 'HarborLightsBot/1.0'
    }
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status == 204:
                return {}
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode('utf-8', errors='ignore')
        raise RuntimeError(f"API HTTPError {e.code} for {method} {path}: {err_body}")
    except Exception as e:
        raise RuntimeError(f"API request failed for {method} {path}: {e}")

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, 'r') as f:
                return json.load(f)
        except Exception:
            pass
    return {
        'counter': 0,
        'peak_equity': 100000.0,
        'cooldowns': {},
        'entry_prices': {}
    }

def save_state(state):
    try:
        with open(STATE_FILE, 'w') as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print(f"Warning: failed to save state: {e}", file=sys.stderr)

def run_bot(once=False, dry_run=False):
    api_key = os.environ.get('CT_API_KEY', '')
    commit8 = os.environ.get('RACE_COMMIT8', '00000000')
    api_url = os.environ.get('PREDICTED_API_URL', 'https://api.predicted.gg')
    symbols_env = os.environ.get('SYMBOLS', 'BTC-USD,ETH-USD,SOL-USD')
    symbols = [s.strip() for s in symbols_env.split(',') if s.strip()]
    deadline_str = os.environ.get('DEADLINE_UTC', '')

    if not dry_run and not api_key:
        print("Error: CT_API_KEY environment variable is required.", file=sys.stderr)
        sys.exit(1)

    deadline = None
    if deadline_str:
        try:
            deadline = datetime.fromisoformat(deadline_str.replace('Z', '+00:00'))
        except Exception:
            pass

    state = load_state()
    counter = state.get('counter', 0)
    peak_equity = state.get('peak_equity', 100000.0)
    cooldowns = state.get('cooldowns', {})
    entry_prices = state.get('entry_prices', {})

    while True:
        cycle_start = datetime.now(timezone.utc)
        print(f"--- Cycle started at {cycle_start.isoformat()} ---")

        if deadline:
            now_utc = datetime.now(timezone.utc)
            time_to_deadline = (deadline - now_utc).total_seconds()
            if time_to_deadline <= 5400 and time_to_deadline > 0:
                print("Within 90 minutes of DEADLINE_UTC. Flattening all positions.")
                # Flatten logic
                account = {} if dry_run else api_request('GET', '/v1/account', api_url, api_key)
                positions = {} if dry_run else api_request('GET', '/v1/positions', api_url, api_key)
                # Simplified flatten execution
                if dry_run:
                    print("[DRY RUN] Flattening all assets due to deadline approach.")
                else:
                    # Execute market sell/flatten for existing positions
                    pos_list = positions.get('positions', []) if isinstance(positions, dict) else positions
                    for p in pos_list:
                        sym = p.get('symbol')
                        qty = float(p.get('quantity', 0))
                        if sym and qty > 0:
                            slices = slice_plan(str(-qty), 3)
                            for slice_qty in slices:
                                counter += 1
                                client_order_id = f"mf1.{commit8}.{counter}"
                                order_payload = {
                                    "client_order_id": client_order_id,
                                    "symbol": sym,
                                    "asset_class": "crypto",
                                    "side": "sell",
                                    "type": "market",
                                    "qty": str(abs(slice_qty)),
                                    "time_in_force": "gtc"
                                }
                                try:
                                    api_request('POST', '/v1/orders', api_url, api_key, order_payload)
                                except Exception as e:
                                    print(f"Error flattening {sym}: {e}", file=sys.stderr)
                state['counter'] = counter
                save_state(state)
                print("Deadline shutdown sequence complete.")
                if once:
                    break
                time.sleep(1800)
                continue

        # Fetch account and positions
        account = {}
        positions_map = {}
        if not dry_run:
            try:
                account = api_request('GET', '/v1/account', api_url, api_key)
            except Exception as e:
                print(f"Error fetching account: {e}", file=sys.stderr)
                account = {'equity': 100000.0, 'cash': 100000.0}

            try:
                pos_res = api_request('GET', '/v1/positions', api_url, api_key)
                positions_map = {item["symbol"]: {"quantity": float(item["qty"]), "market_value": float(item["market_value"]), "avg_entry_price": float(item["avg_cost"])} for item in pos_res.get("items", [])}
            except Exception as e:
                print(f"Error fetching positions: {e}", file=sys.stderr)
        else:
            account = {'equity': 100000.0, 'cash': 100000.0}

        equity = float(account.get('equity', 100000.0))
        if equity > peak_equity:
            peak_equity = equity
        state['peak_equity'] = peak_equity
        drawdown = max(0.0, (peak_equity - equity) / peak_equity) if peak_equity > 0 else 0.0

        now_ts = time.time()
        # Clean expired cooldowns
        expired_cds = [s for s, ts in cooldowns.items() if now_ts >= ts]
        for s in expired_cds:
            del cooldowns[s]

        plans = []
        gross_notional = 0.0
        symbol_signals = {}

        for symbol in symbols:
            try:
                candles = fetch_coinbase_candles(symbol)
                if not candles:
                    continue
                sig = trend_signal(candles)
                symbol_signals[symbol] = sig
                mark_price = candles[-1]['close']

                # Check risk actions if in position
                pos_info = positions_map.get(symbol, {'quantity': 0, 'market_value': 0, 'avg_entry_price': 0})
                current_qty = pos_info['quantity']
                avg_entry = pos_info['avg_entry_price']

                action = 'hold'
                if current_qty > 0 and avg_entry > 0:
                    action = risk_action(avg_entry, mark_price, STOP_LOSS_PCT, TAKE_PROFIT_PCT)

                if symbol in cooldowns:
                    fraction = 0.0
                    print(f"{symbol}: in cooldown until {datetime.fromtimestamp(cooldowns[symbol], tz=timezone.utc).isoformat()}")
                elif action == 'stop':
                    print(f"{symbol}: STOP LOSS triggered. Flattening and setting cooldown.")
                    fraction = 0.0
                    cooldowns[symbol] = now_ts + (COOLDOWN_HOURS * 3600)
                    if current_qty > 0:
                        # Force target notional to 0
                        pass
                elif action == 'trim':
                    print(f"{symbol}: TAKE PROFIT TRIM triggered.")
                    # Target fraction halved or target qty halved
                    base_frac = asset_fraction(sig, drawdown)
                    fraction = max(0.0, base_frac * 0.5)
                else:
                    fraction = asset_fraction(sig, drawdown)

                target_notional = equity * fraction
                gross_notional += target_notional
                plans.append({
                    'symbol': symbol,
                    'mark_price': mark_price,
                    'target_notional': target_notional,
                    'current_qty': current_qty,
                    'current_notional': pos_info['market_value'],
                    'action': action
                })
            except Exception as e:
                print(f"Error processing symbol {symbol}: {e}", file=sys.stderr)

        # Enforce gross exposure cap (7.5%)
        max_gross = equity * GROSS_EXPOSURE_CAP
        if gross_notional > max_gross and gross_notional > 0:
            scale = max_gross / gross_notional
            for p in plans:
                p['target_notional'] *= scale

        # Execute orders
        for p in plans:
            symbol = p['symbol']
            mark_price = p['mark_price']
            target_notional = p['target_notional']
            current_qty = p['current_qty']

            # If symbol in cooldown and not yet flat, force target to 0
            if symbol in cooldowns and current_qty > 0:
                target_notional = 0.0

            target_qty = target_notional / mark_price if mark_price > 0 else 0.0
            diff_qty = target_qty - current_qty
            diff_notional = abs(diff_qty * mark_price)

            if diff_notional < MIN_ORDER_NOTIONAL:
                continue

            slices = slice_plan(str(diff_qty), 3)
            print(f"{symbol}: adjusting position from {current_qty:.4f} to {target_qty:.4f} in {len(slices)} slices (diff notional: ${diff_notional:.2f})")

            for slice_qty_str in slices:
                q_dec = Decimal(slice_qty_str)
                if q_dec.is_zero():
                    continue
                side = 'buy' if q_dec > 0 else 'sell'
                abs_qty_str = str(q_dec.copy_abs().quantize(Decimal('0.000001'), rounding=ROUND_DOWN))

                counter += 1
                client_order_id = f"mf1.{commit8}.{counter}"
                order_payload = {
                    "client_order_id": client_order_id,
                    "symbol": symbol,
                    "asset_class": "crypto",
                    "side": side,
                    "type": "market",
                    "qty": abs_qty_str,
                    "time_in_force": "gtc"
                }

                if dry_run:
                    print(f"[DRY RUN] POST /v1/orders payload: {json.dumps(order_payload)}")
                else:
                    try:
                        res = api_request('POST', '/v1/orders', api_url, api_key, order_payload)
                        print(f"Order placed successfully: {res}")
                    except Exception as e:
                        print(f"Failed to place order for {symbol}: {e}", file=sys.stderr)

        state['counter'] = counter
        state['cooldowns'] = cooldowns
        save_state(state)

        if dry_run:
            print("[DRY RUN] Cycle completed. Exiting due to dry-run mode.")
            break

        if once:
            print("Once mode completed.")
            break

        print(f"Cycle finished. Sleeping for 1800 seconds...")
        time.sleep(1800)

def main():
    dry_run = '--dry-run' in sys.argv
    once = '--once' in sys.argv or dry_run
    run_bot(once=once, dry_run=dry_run)

if __name__ == '__main__':
    main()
