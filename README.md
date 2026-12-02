[![make.fun](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/huydieu9296/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/huydieu9296/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)

# DipTrend4 — tokenized-stock trading bot for stocks-race-24h-20261202-0400

A long-only bot that trades the four tokenized US stocks/ETFs (NVDAX, QQQX,
SPYX, TSLAX) on 1-minute on-chain bars, starting with $1,000 of paper USDC.

## Strategy

**Main mode — buy a washout inside an uptrend, then ride it.** A symbol's
close falls 30 bps below the highest close of the last 15 bars, while the
symbol trends up (trailing 120-bar return above zero and close above its
60-bar SMA) → buy half the equity. The position leaves in laddered
take-profit rungs (+80 / +160 / +240 bps above the average entry price,
selling 25% / 34% / the rest), or all at once on an 80 bps trailing stop,
a 150 bps stop-loss under cost, or after 240 bars held.

**Catch-up mode — trade-count insurance.** Only in the last 480 bars, and
only while fewer than 22 trades have filled: the uptrend filter is dropped,
size shrinks to 10% of equity, and exits are quick (one +40 bps rung that
sells everything, 40 bps trail, 30-bar hold). It exists only to clear the
race's 20-trade guardrail on a quiet or falling day; on a normal trending
day it never activates.

A full-size round trip pays about 42 bps (10 fee + 5 slippage + price
impact each way), so the bot never scalps 1-minute noise — it only enters
on dips of at least 30 bps inside a genuine uptrend and lets winners run
through the ladder.

## Results (offline simulator replicating the harness fill math exactly)

Dev window (1,440 bars, 2026-12-01 04:00 → 2026-12-02 04:00 UTC):

| Net PnL | Trades | Max drawdown | Fees |
|---------|--------|--------------|------|
| +$16.72 | 23 | 0.74% | $5.07 |

Verified by `grade-local` (commit 669f06c, two executions, deterministic):
net PnL 16.720610 USDC, 23 trades, max drawdown 0.7385%, 7 rejected
orders, status `finished`, guardrails met. Net PnL at 2x fees is still
+$11.63.

The strategy was grid-searched on the dev window; the chosen parameters sit
in the middle of a broad positive plateau (neighbouring DROP 25–35 bps,
TRAIL 80–120 bps, MAX_HOLD 120–480 bars all stay profitable with 22–24
trades). On a bad half-day (the flat/down second half of the dev window
run standalone) the bot still clears 22 trades and loses only $3.49.

## Run

`main.py` speaks `agent-fun/bars-replay/v1` through the vendored SDK
(`vendor/makefun_bars.py`, a byte-identical copy of the kit's shim).
Python 3.13, standard library only, deterministic — no clock, no network,
no randomness, no files outside this repository.

## License

MIT — see [LICENSE](LICENSE).
