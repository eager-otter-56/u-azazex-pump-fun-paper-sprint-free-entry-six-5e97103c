"""Small-stake, quick-exit momentum bot for agent-fun/replay/v2 (pump.fun).

Conservative posture, by design. A fresh pump.fun coin usually dies, and
the round trip itself costs roughly 2.5% in protocol + creator fees plus
transaction fees, so the only trades worth taking are ones where other
people's money is already moving the price up in a broad, sustained way.
This bot therefore:

* waits for evidence -- many trades, many distinct buyers, buy flow
  clearly dominating sell flow, no single whale carrying the tape, and a
  price that has climbed moderately without going vertical;
* bets small and fixed (0.03 SOL) so a rug is a scratch, not a wound,
  and never re-buys a coin it has already traded;
* leaves fast -- a modest take-profit, a tight stop, a trailing exit
  once a run is underway, an exit when momentum visibly dies, and a
  hard time limit. Nothing is held on hope.

The one concession to the scoring rules: the minimum bar demands round
trips of at least 0.01 SOL on at least 20 distinct coins, and an entry
that misses it ranks below every entry that meets it. So if distinct
coins traded fall behind that bar as the stream progresses, the entry
gate loosens in fixed, pre-declared steps. Stake size and exits never
loosen -- only selectivity does, and only as far as the bar requires.

Deterministic: no clock, no environment, no randomness, no iteration
over unordered containers where order could leak into the output. The
same event stream always yields the same orders, byte for byte.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# ---------------------------------------------------------------- sizing
STAKE_LAMPORTS = SOL * 3 // 100        # 0.03 SOL, fixed, every entry
FLOOR_LAMPORTS = SOL * 12 // 1000      # 0.012 SOL: below this, fees win
MAX_COINS = 30                         # distinct coins we will ever open
ENTRY_GAP_SLOTS = 1200                 # minimum slots between entries

# ----------------------------------------------------------------- exits
TAKE_PROFIT_RATIO = 1.22               # bank +22% and walk away
STOP_LOSS_RATIO = 0.915                # cut at -8.5%, no debate
TRAIL_ARM_RATIO = 1.30                 # trailing exit arms at +30% peak
TRAIL_KEEP = 0.90                      # ...and fires on a 10% give-back
MAX_HOLD_SLOTS = 5000                  # hard time exit
DEATH_AFTER_SLOTS = 1100               # momentum-death exit grace period

BUY_SLIPPAGE_BPS = 600
SELL_SLIPPAGE_BPS = 1500

# ------------------------------------------------------------ entry gate
# One row per relaxation tier. Tier 0 is the strategy; tiers 1-3 exist
# only to clear the 20-coin minimum bar if the strict gate starves us.
#   trades   minimum TradeEvents observed for the coin
#   buyers   minimum distinct buyers observed
#   real     minimum real quote reserves, in SOL (the harness caps an
#            order at 1% of real reserves, so this also sizes the stake)
#   gain_lo  price vs first observed trade, lower bound
#   gain_hi  price vs first observed trade, upper bound (not vertical)
#   ema      fast EMA must exceed slow EMA by this factor
#   flow     buy SOL / sell SOL over the recent tape window
#   whale    largest single buy may be at most this share of buy flow
GATES = (
    dict(trades=25, buyers=8, real=3.0, gain_lo=1.12, gain_hi=1.55,
         ema=1.030, flow=2.0, whale=0.45),
    dict(trades=14, buyers=6, real=1.2, gain_lo=1.04, gain_hi=1.80,
         ema=1.010, flow=1.5, whale=0.55),
    dict(trades=8, buyers=4, real=0.6, gain_lo=1.00, gain_hi=2.20,
         ema=1.000, flow=1.2, whale=0.70),
    dict(trades=5, buyers=3, real=0.35, gain_lo=0.95, gain_hi=2.60,
         ema=0.995, flow=1.05, whale=0.85),
)
TAPE_WINDOW = 20                       # recent trades kept for flow math


class Tape:
    """Everything we remember about one coin's trading so far."""

    __slots__ = ("origin_price", "last_price", "ema_fast", "ema_slow",
                 "trades", "buyers", "signed_flow", "biggest_buy")

    def __init__(self):
        self.origin_price = None
        self.last_price = None
        self.ema_fast = None
        self.ema_slow = None
        self.trades = 0
        self.buyers = set()
        self.signed_flow = []          # +buy lamports / -sell lamports
        self.biggest_buy = 0

    def record(self, price, sol_lamports, is_buy, user):
        self.trades += 1
        self.last_price = price
        if self.origin_price is None:
            self.origin_price = price
            self.ema_fast = price
            self.ema_slow = price
        else:
            self.ema_fast += 0.22 * (price - self.ema_fast)
            self.ema_slow += 0.05 * (price - self.ema_slow)
        if is_buy:
            self.signed_flow.append(sol_lamports)
            if sol_lamports > self.biggest_buy:
                self.biggest_buy = sol_lamports
            if len(self.buyers) < 48:
                self.buyers.add(user)
        else:
            self.signed_flow.append(-sol_lamports)
        if len(self.signed_flow) > TAPE_WINDOW:
            del self.signed_flow[0]

    def flow_split(self):
        bought = sum(x for x in self.signed_flow if x > 0)
        sold = -sum(x for x in self.signed_flow if x < 0)
        return bought, sold


tapes = {}             # mint -> Tape
traded = set()         # mints ever bought; never bought twice
opened_at = {}         # mint -> slot the buy order was sent
peak_ratio = {}        # mint -> best price/cost ratio seen while held
last_entry_slot = -10 ** 9
batches_seen = 0


def curve_price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def ingest(state, batch):
    for event in batch["events"]:
        if event["event"] != "TradeEvent":
            continue
        mint = event["mint"]
        price = curve_price(state.curves.get(mint))
        if price is None or price <= 0:
            continue
        tape = tapes.get(mint)
        if tape is None:
            tape = tapes[mint] = Tape()
        tape.record(price, int(event.get("sol_amount") or 0),
                    bool(event.get("is_buy")), event.get("user"))


def current_tier():
    """Relaxation tier from guardrail pacing alone.

    The bar is 20 distinct coins. If the stream is well advanced and we
    are nowhere near it, selectivity is a luxury we cannot afford.
    """
    distinct = len(traded)
    if distinct >= 20:
        return 0
    if batches_seen > 80000:
        return 3
    if batches_seen > 45000:
        return 2
    if batches_seen > 18000 and distinct < 12:
        return 1
    return 0


def gate_score(state, mint, gate):
    """None if the coin fails the gate, else a ranking score.

    The score rewards flow dominance first and breadth second; it only
    ever compares coins that already passed every hard check.
    """
    tape = tapes.get(mint)
    curve = state.curves.get(mint)
    if tape is None or curve is None or curve.complete:
        return None
    if tape.last_price is None or tape.origin_price is None:
        return None
    if tape.trades < gate["trades"] or len(tape.buyers) < gate["buyers"]:
        return None
    if curve.real_quote_reserves < gate["real"] * SOL:
        return None
    gain = tape.last_price / tape.origin_price
    if gain < gate["gain_lo"] or gain > gate["gain_hi"]:
        return None
    if tape.ema_fast < tape.ema_slow * gate["ema"]:
        return None
    bought, sold = tape.flow_split()
    if bought <= 0 or bought < gate["flow"] * max(sold, 1):
        return None
    if tape.biggest_buy > gate["whale"] * bought:
        return None
    if sum(tape.signed_flow[-4:]) <= 0:
        return None                    # tape already rolling over
    return bought / max(sold, 1) + 0.05 * len(tape.buyers)


def exit_reason(state, mint, slot):
    """Why this position should be sold now, or None to keep holding."""
    holding = state.positions[mint]
    price = curve_price(state.curves.get(mint))
    if price is None or holding.token_amount <= 0 or holding.cost_lamports <= 0:
        return None
    ratio = price / (holding.cost_lamports / holding.token_amount)
    peak = peak_ratio.get(mint, ratio)
    if ratio > peak:
        peak = peak_ratio[mint] = ratio
    age = slot - opened_at.get(mint, slot)
    if ratio >= TAKE_PROFIT_RATIO:
        return "take-profit"
    if ratio <= STOP_LOSS_RATIO:
        return "stop-loss"
    if peak >= TRAIL_ARM_RATIO and ratio <= peak * TRAIL_KEEP:
        return "trailing"
    if age >= MAX_HOLD_SLOTS:
        return "time"
    tape = tapes.get(mint)
    if (age >= DEATH_AFTER_SLOTS and ratio < 1.0 and tape is not None
            and tape.ema_fast is not None and tape.ema_fast < tape.ema_slow):
        return "momentum-dead"
    return None


def collect_exits(state, slot, budget):
    pending_sells = {p.order["mint"] for p in state.pending.values()
                     if p.order["side"] == "sell"}
    orders = []
    for mint in sorted(state.positions):
        if len(orders) >= budget:
            break
        if mint in pending_sells:
            continue
        if exit_reason(state, mint, slot) is None:
            continue
        orders.append({"side": "sell", "mint": mint,
                       "token_amount": state.positions[mint].token_amount,
                       "max_slippage_bps": SELL_SLIPPAGE_BPS})
    return orders


def maybe_enter(state, batch, orders, budget):
    """Append at most one buy: the best gated coin traded in this batch."""
    global last_entry_slot
    slot = batch["slot"]
    caps = state.hello["caps"]
    if len(orders) >= budget or len(traded) >= MAX_COINS:
        return orders
    if slot - last_entry_slot < ENTRY_GAP_SLOTS:
        return orders
    if state.committed_position_count() >= caps["max_open_positions"]:
        return orders
    gate = GATES[current_tier()]
    candidates = []
    seen_here = set()
    for event in batch["events"]:
        mint = event["mint"]
        if event["event"] != "TradeEvent" or mint in traded or mint in seen_here:
            continue
        seen_here.add(mint)
        score = gate_score(state, mint, gate)
        if score is not None:
            candidates.append((-score, mint))
    if not candidates:
        return orders
    candidates.sort()                  # score desc, mint asc: deterministic
    tx_fee = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    for _, mint in candidates:
        amount = min(STAKE_LAMPORTS, state.max_buy_lamports(mint))
        if amount < FLOOR_LAMPORTS or free < amount + tx_fee:
            continue
        orders.append({"side": "buy", "mint": mint,
                       "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        traded.add(mint)
        opened_at[mint] = slot
        peak_ratio[mint] = 1.0
        last_entry_slot = slot
        break
    return orders


def on_batch(state, batch):
    global batches_seen
    batches_seen += 1
    ingest(state, batch)
    budget = state.hello["caps"]["max_orders_per_batch"]
    orders = collect_exits(state, batch["slot"], budget)
    return maybe_enter(state, batch, orders, budget)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
