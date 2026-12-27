# Volcano Perp Desk

[![make.fun](https://make.fun/badge/predicted-perps-week-01.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![rank](https://make.fun/badge/predicted-perps-week-01/mohamad824/predicted-perps-week-01-v1/rank.svg)](https://make.fun/bounty/predicted-perps-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/mohamad824/predicted-perps-week-01-v1/reward.svg)](https://make.fun/bounty/predicted-perps-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-perps-week-01)

AGGRESSIVE but bracketed concentrated momentum perps desk racing on predicted.gg for a week.

## Universe
Liquid Hyperliquid USD perps only (`<BASE>-PERP.HYPERLIQUID`, `asset_class crypto`):
BTC ETH SOL XRP HYPE UNI TAO STRK ZEC XMR NEAR ENA WLD LIT.

## Signal
Per-coin score from Hyperliquid public info API (`metaAndAssetCtxs` + `candleSnapshot` 1h):
- Vol-normalized momentum blend of 6h / 24h / 72h returns.
- Funding tilt: prefer receiving funding, penalize paying > 0.01%/h.
- Exclude coins with |24h move| > 15% (blow-off / funding trap) or 1h vol > 1.8%.

## Portfolio
- Top 4 positive scores long; bottom 2 negative scores short only if clearly negative.
- Gross target 2.8x equity, net cap 2.0x, per-name cap 0.85x, weights proportional to score capped.
- Order slices at most 20% of equity each (under the 25% rule), market orders.
- `client_order_id` = `mf1.<commit8>.<n>`, monotonic, persisted in `~/.volcano-perp-state.json`.

## Risk brackets (UTC daily)
- Flatten all if day PnL <= -2.5% of equity.
- Trim half at +7%, flatten at +10%.
- Trailing stop: flatten if drawdown from intraday equity peak >= 1.8% after being up >2%.
- Never exceed 3.2x gross even after drift; reduce largest first.
- Rebalance only trades deltas > 5% of equity to limit fees/churn.
- Handles partial fills and HTTP errors gracefully; continues other names; never prints the API key.

## How to run

```bash
# dry-run: prints plan JSON (scores, target weights, orders), no posting
python3 bot.py

# live: posts orders to predicted.gg (COMMIT8 required)
COMMIT8=<commit8> python3 bot.py --live

# status: print equity/cash/positions
python3 bot.py --status

# flatten: close all positions with tagged orders
python3 bot.py --flatten
```

Paper only. Aggressive-risk warning: leveraged crypto perps trading carries substantial risk of loss, including liquidation (floor -100 per liquidation). Min 10 perp fills required. This is an aggressive momentum strategy; losses can exceed expectations.
