"""DipTrend4: trend-filtered dip-catch bot for stocks-race-24h-20261202-0400.

Strategy (long-only, one cycle per symbol at a time):
  MAIN MODE -- buy a washout inside an uptrend, then ride it:
    * ENTRY: a symbol's close falls DROP bps below the highest close of
      the last W bars, while the symbol trends up (its close is above its
      trailing TREND_W-bar return's start AND above its SMA_W). Size is
      SIZE_FRAC of equity (at most the 50% weight cap by construction).
    * EXIT: the position leaves in laddered take-profit rungs (+100 /
      +200 / +300 bps above the average entry price, selling 25% / 34% /
      the rest), or all at once on an 80 bps trailing stop, a 150 bps
      stop-loss under cost, or after 240 bars held.
  CATCH-UP MODE -- only in the last 480 bars, and only while fewer than
    CATCH_TARGET trades have filled: the uptrend filter is dropped, size
    shrinks to CATCH_SIZE_FRAC of equity, and exits are quick (one
    +CATCH_TP rung that sells everything, tight trail, short hold).
    It exists only to clear the race's 20-trade guardrail on a quiet or
    falling day; on a normal trending day it never activates.
  No entry is placed in the last TAIL bars (no time left to exit cleanly),
  and no order is placed on the last batch (the harness rejects it).

Costs: a full-size round trip pays about 42 bps (10 fee + 5 slippage +
price impact each way), so entries only trigger on dips of at least
DROP bps inside a genuine uptrend, and exits let winners run through
the ladder instead of scalping 1-minute noise (which loses to fees).

Protocol: agent-fun/bars-replay/v1, spoken through the vendored SDK
(vendor/makefun_bars.py, a byte-identical copy of the kit's shim).
Standard library only, deterministic (no clock, no network, no random,
no files outside the repo). All comparisons are exact integer
cross-multiplications; no floats anywhere in the decision path.

Offline grade (simulator replicating the harness fill math exactly):
  dev window: net PnL +$16.72, 23 trades, max drawdown 0.74%, fees $5.07
  (see NOTES.md in the parent directory for the full grid search).
Verified by grade-local v2 (commit 669f06c): net PnL 16.720610 USDC,
23 trades, max drawdown 0.7385%, fees 5.074571 USDC, 7 rejected orders,
status finished, guardrails met, action_log_sha256
a292774f0085443a99c0305b3e4f1dc5d3d4990947ecacb83d45f6af31476301,
L1 regrade reproduced byte for byte (deterministic).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

# --- tuned parameters (grid-searched on the dev window; see NOTES.md) ---
W = 15                # dip lookback: highest close of the last W bars
DROP_BPS = 30         # entry: close this far below that high
TRAIL_BPS = 80        # trailing stop below the highest close since entry
STOP_BPS = 150        # stop-loss under cost
RUNGS_BPS = (100, 200, 300)  # take-profit rungs above average entry price
RUNGS_FRAC_NUM = (25, 34, 100)  # of the remaining position each rung sells
RUNGS_FRAC_DEN = 100
MAX_HOLD = 240        # bars before a position is closed for age
SIZE_FRAC_NUM = 1     # entry size: 1/2 of equity
SIZE_FRAC_DEN = 2
TREND_W = 120         # uptrend: trailing return over this many bars > 0
SMA_W = 60            # ... and close above this SMA
TAIL_BARS = 60        # no entry in the last TAIL_BARS bars
MAX_SLIP_BPS = 300    # max slippage on every order
TOTAL_BARS = 1440     # every window of this competition is 1,440 bars
# --- catch-up insurance (last 480 bars, while trades < target) ---
CATCH_START = TOTAL_BARS - 480
CATCH_TARGET = 22
CATCH_SIZE_NUM = 1
CATCH_SIZE_DEN = 10
CATCH_DROP_BPS = 20
CATCH_TP_BPS = 40
CATCH_TRAIL_BPS = 40
CATCH_HOLD = 30

MIN_NOTIONAL = 1_000_000  # 1 USDC, in micro-USDC (from hello.fees)


class Cycle:
    """One symbol's open cycle: entry bar, peak close, rung reached."""

    __slots__ = ("entry_bar", "peak", "rung", "cool_until")

    def __init__(self):
        self.entry_bar = -1
        self.peak = 0
        self.rung = 0
        self.cool_until = -1


class Bot:
    def __init__(self):
        self.symbols = []
        self.hist = {}       # symbol -> list of closes seen (ints)
        self.cycle = {}      # symbol -> Cycle
        self.trades = 0      # filled orders so far (flatten closes excluded)
        self.n_orders = 0    # client_id counter
        self.scales = {}     # symbol -> (price_scale, qty_scale)
        self.quote_scale = 6
        self.min_notional = MIN_NOTIONAL

    def _cid(self, kind):
        self.n_orders += 1
        return "%s%d" % (kind, self.n_orders)

    def _avg_price(self, sym, held):
        # Average entry price (price_scale units) from cost / qty.
        ps, qs = self.scales[sym]
        return held.cost * 10 ** (qs + ps) // (held.qty * 10 ** self.quote_scale)

    def _uptrend(self, sym):
        h = self.hist[sym]
        if len(h) < TREND_W:
            return False
        if h[-1] <= h[-TREND_W]:
            return False
        sma = sum(h[-SMA_W:]) // SMA_W
        return h[-1] >= sma

    def _catchup(self, bar):
        return bar >= CATCH_START and self.trades < CATCH_TARGET

    def on_batch(self, state, batch):
        # Fold this batch's fills into the cycle state first: a buy fill
        # opens the cycle, and every filled order counts toward the
        # catch-up target. (Flatten closes carry client ids starting
        # with "_" and never count.)
        bar = state.seq - state.warmup_bars
        for fill in batch["fills"]:
            cid = fill["client_id"]
            if cid.startswith("_"):
                continue
            if fill["status"] != "filled":
                continue
            self.trades += 1
            if fill["side"] == "buy" and cid[0] in ("e", "c"):
                cyc = self.cycle[fill["symbol"]]
                if cyc.entry_bar < 0:
                    cyc.entry_bar = bar
                    cyc.peak = int(fill["price"])
                    cyc.rung = 0
        # Record the closes this batch carried (a symbol absent from the
        # batch has a gap there and its history does not advance).
        for b in batch["bars"]:
            self.hist[b["symbol"]].append(int(b["c"]))
        if state.warming_up or bar < 0 or bar >= TOTAL_BARS - 1:
            return []
        catch = self._catchup(bar)
        trail = CATCH_TRAIL_BPS if catch else TRAIL_BPS
        max_hold = CATCH_HOLD if catch else MAX_HOLD
        rungs = (CATCH_TP_BPS,) if catch else RUNGS_BPS
        fracs = (100,) if catch else RUNGS_FRAC_NUM
        orders = []
        cash = state.cash
        equity = state.equity
        for sym in self.symbols:
            close = state.close(sym)
            if close is None:
                continue
            held = state.positions.get(sym)
            cyc = self.cycle[sym]
            if held is not None:
                if close > cyc.peak:
                    cyc.peak = close
                avg = self._avg_price(sym, held)
                cost = held.cost
                val = state.value(sym, held.qty, close)
                rung = cyc.rung
                if rung < len(rungs) and close * 10000 >= avg * (10000 + rungs[rung]):
                    num = fracs[rung]
                    qty = held.qty if num >= 100 else held.qty * num // RUNGS_FRAC_DEN
                    if qty > 0 and state.value(sym, qty, close) >= self.min_notional:
                        orders.append({"side": "sell", "symbol": sym, "qty": qty,
                                       "max_slippage_bps": MAX_SLIP_BPS,
                                       "client_id": self._cid("t")})
                        cyc.rung = rung + 1
                        if qty >= held.qty:
                            cyc.cool_until = bar
                            cyc.entry_bar = -1
                        continue
                exit_now = False
                if close * 10000 <= cyc.peak * (10000 - trail):
                    exit_now = True
                elif val * 10000 <= cost * (10000 - STOP_BPS):
                    exit_now = True
                elif bar - cyc.entry_bar >= max_hold:
                    exit_now = True
                if exit_now:
                    orders.append({"side": "sell", "symbol": sym, "qty": held.qty,
                                   "max_slippage_bps": MAX_SLIP_BPS,
                                   "client_id": self._cid("x")})
                    cyc.cool_until = bar
                    cyc.entry_bar = -1
            else:
                if bar > TOTAL_BARS - TAIL_BARS:
                    continue
                if bar < cyc.cool_until:
                    continue
                h = self.hist[sym]
                if len(h) < W:
                    continue
                if not catch and not self._uptrend(sym):
                    continue
                drop = CATCH_DROP_BPS if catch else DROP_BPS
                ref = max(h[-W:])
                if close * 10000 <= ref * (10000 - drop):
                    if catch:
                        notional = equity * CATCH_SIZE_NUM // CATCH_SIZE_DEN
                    else:
                        notional = equity * SIZE_FRAC_NUM // SIZE_FRAC_DEN
                    if notional >= self.min_notional:
                        orders.append({"side": "buy", "symbol": sym,
                                       "notional_quote_units": notional,
                                       "max_slippage_bps": MAX_SLIP_BPS,
                                       "client_id": self._cid("c" if catch else "e")})
        return orders


def main():
    bot = Bot()

    def on_hello(state):
        bot.symbols = [s["symbol"] for s in state.hello["symbols"]]
        bot.hist = {s: [] for s in bot.symbols}
        bot.cycle = {s: Cycle() for s in bot.symbols}
        bot.scales = {s["symbol"]: (s["price_scale"], s["qty_scale"])
                      for s in state.hello["symbols"]}
        bot.quote_scale = state.hello["capital"]["quote_scale"]
        bot.min_notional = int(state.hello["fees"]["min_notional_quote_units"])

    makefun_bars.run(bot.on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
