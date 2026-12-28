# predicted-crypto-week-02

[![make.fun · predicted-crypto-week-02](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/tronolllanj-creator/predicted-crypto-week-02/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/tronolllanj-creator/predicted-crypto-week-02/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
Harbor Lights Crypto is a cautious, production-ready live paper-trading bot designed for predicted.gg crypto markets. It employs a diversified, disciplined trend-following strategy across BTC-USD, ETH-USD, and SOL-USD spot markets, focusing on risk-adjusted consistency to maximize the annualized MPPM (Mean Percentage Per Period) score with a steep variance penalty ($\gamma=10$) across eight UTC calendar-day splits.

## Strategy & Scoring Overview

- **Objective:** Maximize MPPM score with $\gamma=10$ over 8 UTC day splits (365 periods/year). Daily volatility is heavily penalized, and liquidations score $-100$.
- **Instruments:** Spot trading on BTC-USD, ETH-USD, and SOL-USD.
- **Position Rules:** Long or flat only (no leverage, no shorting). Each asset is capped at 2.5% of total equity, and total gross exposure is capped at 7.5%.
- **Trend Confirmation:** Rides causal uptrends confirmed by a fast EMA (12h) above a slow EMA (48h) alongside positive 12h momentum. Signal strength is derived from the normalized EMA gap and clamped between 0 and 1.
- **Risk Controls:** 
  - Scales down sizing during high realized volatility or drawdowns.
  - Enforces a 3% stop-loss threshold triggering a 24-hour cooldown per asset.
  - Automatically trims holdings into a 4.5% gain.
  - Slices all entries, trims, and exits into small fills (at least 12 fills over the week, with up to 3 slices per asset per cycle).
  - Automatically flattens all positions prior to the configured `DEADLINE_UTC`.

## Architecture & Files

- **`strategy.py`:** Pure mathematical and logical functions with no network dependencies. Implements EMA, momentum, realized volatility, trend signals, asset sizing fractions, slice planning, and risk action rules.
- **`bot.py`:** Live runner script. Fetches hourly Coinbase candles, queries account and position states from predicted.gg (`https://api.predicted.gg`), calculates target exposures, executes sliced orders, manages stop/trim cooldowns, and handles emergency deadline flattening. Persists counter and state in `bot_state.json`.
- **`main.py`:** Sandbox entrypoint. Copies `PREDICTED.json` to the output directory defined by `MAKEFUN_OUTPUT_DIR` (or `/output`), ensures correct permissions, and prints a deterministic summary line.
- **`backtest.py`:** Offline evaluation tool. Pulls 21 days of Coinbase hourly candles, simulates the strategy hour-by-hour with realistic fees, stops, and trims, and outputs performance metrics including total return, max drawdown, fill counts, and estimated MPPM ($\gamma=10$).

## Environment Variables

To run the live bot (`bot.py`), configure the following environment variables:

- `CT_API_KEY`: Bearer token for authentication against predicted.gg (`POST /v1/orders`).
- `RACE_COMMIT8`: Eight-character commit hash used for order tagging (`mf1.<commit8>.<n>`).
- `DEADLINE_UTC`: ISO timestamp defining when all positions must be flattened.
- `PREDICTED_API_URL` (optional): Base API URL (defaults to `https://api.predicted.gg`).
- `SYMBOLS` (optional): Comma-separated list of symbols (defaults to `BTC-USD,ETH-USD,SOL-USD`).

## Usage

Run a dry-run test of the bot without placing live orders:

```bash
python3 bot.py --dry-run
```

Run a single live cycle:

```bash
python3 bot.py --once
```

Run the backtest suite:

```bash
python3 backtest.py
```

## License & Credits

Distributed under the MIT License.

<sub

>Built for the <a href="https://make.fun">make.fun</a> predicted.gg bounty program.</sub>
