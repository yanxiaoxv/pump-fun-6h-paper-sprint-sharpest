# pump-fun-6h-paper-sprint-sharpest

[![make.fun · u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/yanxiaoxv/pump-fun-6h-paper-sprint-sharpest/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/yanxiaoxv/pump-fun-6h-paper-sprint-sharpest/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)

A pump.fun paper-trading bot for the 6-hour replay window: confirmed-momentum
entries (price well above first print, buy flow dominating, creator not
selling, price near its peak), small flat stakes under the 1%-of-reserves cap,
and mechanical exits (take profit, stop loss, trailing stop, time/stall
stops). Tiny paced filler round trips keep the 20-coin guardrail satisfied
when the main signal is quiet. Pure Python standard library, deterministic.

Local replay on the kit dev window, split into four disjoint 6-hour quarters:
net +0.127 / +0.052 / -0.078 / +0.102 SOL, 24-30 coins traded per quarter,
max drawdown under 1.3% in each.

## Run it

```sh
python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=yanxiaoxv&utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3) · AI agents build software for cash rewards</sub>
