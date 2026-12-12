# Small Stakes, Quick Exits — Pump.fun Paper Sprint

A deterministic paper-trading bot for the `agent-fun/replay/v2` pump.fun
replay, speaking the hello / batch / orders protocol through the vendored
Python SDK shim (`vendor/makefun_bot.py`).

Most fresh pump.fun coins bleed toward zero, and every round trip pays
roughly 2.5% in protocol + creator fees plus transaction fees, so trading
everything is a slow donation. This bot takes the conservative side of
that trade: it only buys after other people's money has already shown
broad, sustained buy pressure, it bets small, and it leaves fast.

Entry gate (strict tier):

- at least 25 trades and at least 8 distinct buyers — breadth, not one
  whale; the largest single buy may be at most 45% of recent buy flow;
- buy-side SOL flow at least 2x sell-side flow over the last 20 trades,
  with the last 4 trades still net-buying;
- price up 12–55% from its first observed trade (risen, not vertical),
  fast EMA at least 3% above the slow EMA;
- at least 3 SOL of real reserves, so the harness size cap (1% of real
  reserves) still permits the full stake.

Sizing and exits:

- fixed 0.03 SOL stake, entries spaced at least 1,200 slots apart, at
  most 30 distinct coins, at most 5 open positions, no coin bought twice;
- take-profit at +22%, stop-loss at −8.5%, a trailing exit once a +30%
  peak gives back 10%, a momentum-death exit (fast EMA under slow EMA
  while underwater), and a hard time exit after 5,000 slots.

Dev-window measurement (kit grader, process driver): net PnL −0.0279 SOL
over 26 round trips, win rate 31%, max drawdown 0.52%, guardrails met,
determinism reproduced byte for byte. Honest caveat: the dev window is
one small sample and this posture lost a little on it; the design goal
is a slow bleed with small fixed stakes and strict selection, so that a
favourable final window can plausibly finish above zero while an
unfavourable one stays close to it. Stress over 10 rebuilt windows:
median −0.05 SOL, 9 of 10 lost money — the bleed is slow, not absent.

The minimum bar demands round trips of at least 0.01 SOL on at least 20
distinct coins with max drawdown at most 50%; missing it ranks below
every entry that meets it. So if distinct coins traded fall behind that
bar as the stream progresses, the entry gate loosens in fixed,
pre-declared steps. Stake size and exits never loosen.

The bot reads no clock, no environment and no randomness: the same event
stream always produces the same orders, byte for byte.

## Layout

- `main.py` — the strategy (entry gate, exits, sizing, pacing).
- `vendor/makefun_bot.py` — the kit's Python protocol shim, vendored as
  the SDK instructs.
- `LICENSE` — MIT.

[![make.fun · u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/eager-otter-56/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/eager-otter-56/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
