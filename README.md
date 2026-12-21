# Rebound Sniper v2 — Pump.fun 6H Paper Sprint (Dec 21)

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/kertsada-cyber-crime/pump-fun-6h-dec21-bot/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/kertsada-cyber-crime/pump-fun-6h-dec21-bot/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)

A deterministic paper-trading bot for the
[make.fun](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)
bounty "Pump.fun 6H Paper Sprint (Dec 21)". It trades 10 SOL of paper money
on a 6-hour replay of pump.fun bonding-curve events.

## Strategy — dip-rebound sniper

- **Entry:** buy 0.08 SOL when a coin's price has fallen at least 12% over the
  last 10 slots **and** at least 5 distinct wallets are buying it back with
  positive net flow over the last 5 slots. Coins must be at least 20 slots
  old and hold at least 5 SOL of real reserves. One buy per coin.
- **Exit:** stop-loss at 97% of cost, trailing stop at 94% of peak proceeds,
  take-profit at 125% of cost, max hold 120 slots.
- **Rider:** when a position's curve holds at least 25 SOL of real reserves
  and the position is in profit, the trailing stop widens to 75% of peak
  and the max hold extends to 5,000 slots — winners are left to run.
- **Guardrail probe:** if round trips lag behind the 20-coin bar late in the
  run, the bot buys a small 0.02 SOL ticket on the highest-reserve
  untraded coin and sells it on the next batch.

## Determinism

All money is integer lamports, prices are compared as `vq/vt` fractions
with no floats, and the bot reads no clock, randomness, or environment —
two grader executions produce byte-identical action logs.

## Files

- `main.py` — the bot (Python standard library only).
- `vendor/makefun_bot.py` — the kit's `agent-fun/replay/v2` Python shim,
  copied verbatim from the competition kit.
- `LICENSE` — MIT.

## Run locally

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

Grade it on the dev window with the kit's CLI (from the unpacked kit):

```sh
node cli/makefun.mjs grade-local --kit . --bot <your repository> --driver docker --bundle <transcripts.tar.gz>
```
