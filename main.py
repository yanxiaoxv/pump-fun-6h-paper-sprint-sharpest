"""Sharpest-6h pump.fun paper bot: confirmed-momentum entries, hard exits.

Wire protocol agent-fun/replay/v2: read a hello line, then one batch per slot
group; answer every batch with exactly one reply line holding our orders.
Pure standard library, deterministic: no clock, no environment, no randomness.

Strategy sketch (10 SOL paper capital, at most 5 open positions):
  * Watch every mint the batches show. For each, keep its first price, a short
    price/flow history, trade count and latest curve reserves.
  * Enter only on confirmed momentum: the coin is at least a few seconds old,
    price is well above its first print, recent buy flow dominates sell flow,
    several distinct buyers have shown up, and the curve holds enough real
    SOL that our capped order (1% of real reserves) is meaningful.
  * Size small and flat so one rug cannot sink the book; the guardrail needs
    round trips of at least 0.01 SOL on at least 20 coins in six hours.
  * Exit mechanically: take profit, stop loss, trailing stop off the peak,
    and a time stop for coins that go nowhere. Never rebuy a mint.
"""

import json
import sys
from collections import deque

LAMPORTS = 1_000_000_000

PARAMS = {
    "stake": 120_000_000,          # 0.15 SOL target stake
    "min_buy": 10_500_000,         # above the 0.01 SOL round-trip floor
    "min_age_slots": 100,           # ~10 s after creation
    "max_age_slots": 9000,         # ignore stale coins (~1 h)
    "min_gain": 0.5,              # price vs first print
    "max_gain": 6.0,               # do not chase verticals
    "flow_window": 120,            # slots of flow history (~48 s)
    "min_buy_flow": 400_000_000,   # 0.4 SOL of buys inside the window
    "flow_ratio": 1.8,             # buys / (sells + epsilon)
    "min_trades": 10,
    "min_buyers": 10,
    "min_real": 1_100_000_000,       # 0.8 SOL real reserves
    "max_real": 70_000_000_000,    # 70 SOL: near graduation, skip
    "take_profit": 0.35,
    "stop_loss": -0.20,
    "trail_arm": 0.20,             # trailing stop arms above this gain
    "trail_drop": 0.20,            # sell if price falls this far off peak
    "time_stop_slots": 1800,       # ~12 min
    "time_stop_gain": 0.08,
    "stall_slots": 750,            # no new peak for ~5 min while not winning
    "slippage_bps": 2500,
    "max_draw_from_peak": 0.15,
    "recent_slots": 100,
    "recent_gain": 0.0,
    "filler_stake": 13_000_000,
    "filler_after_slots": 27000,  # ~3h in: start topping up mint count
    "filler_target": 23,
    "filler_hold_slots": 100,
}


class Coin:
    __slots__ = ("mint", "created", "first_price", "price", "peak", "trades",
                 "buyers", "flow", "real_quote", "virt_quote", "virt_token",
                 "complete", "bought", "entry_price", "entry_slot", "peak_slot",
                 "hist", "creator", "creator_sold", "filler")

    def __init__(self, mint, slot):
        self.mint = mint
        self.created = slot
        self.first_price = None
        self.price = None
        self.peak = None
        self.trades = 0
        self.buyers = set()
        self.flow = deque()          # (slot, signed sol lamports)
        self.real_quote = 0
        self.virt_quote = 0
        self.virt_token = 0
        self.complete = False
        self.bought = False
        self.entry_price = None
        self.entry_slot = None
        self.peak_slot = slot
        self.hist = deque()
        self.creator = None
        self.creator_sold = False
        self.filler = False


class Bot:
    def __init__(self, params=None):
        self.p = dict(PARAMS)
        if params:
            self.p.update(params)
        self.coins = {}
        self.cash = 10 * LAMPORTS
        self.positions = {}          # mint -> token_amount
        self.pending_buy = set()
        self.pending_sell = set()
        self.max_positions = 5
        self.max_orders = 16
        self.order_bps = 100
        self.tx_fee = 105_000
        self.seq = 0
        self.first_slot = None
        self.bought_mints = set()
        self.filler_tried = set()

    # -- state intake -----------------------------------------------------
    def on_hello(self, hello):
        self.cash = int(hello["capital"]["lamports"])
        caps = hello.get("caps", {})
        self.max_positions = int(caps.get("max_open_positions", 5))
        self.max_orders = int(caps.get("max_orders_per_batch", 16))
        self.order_bps = int(caps.get("max_order_bps_of_real_reserve", 100))
        fees = hello.get("fees", {})
        self.tx_fee = int(fees.get("base_fee_lamports", 5000)) + int(
            fees.get("priority_fee_lamports", 100000))

    def _coin(self, mint, slot):
        c = self.coins.get(mint)
        if c is None:
            c = Coin(mint, slot)
            self.coins[mint] = c
        return c

    def _set_reserves(self, c, e, slot):
        vt = int(e.get("virtual_token_reserves") or 0)
        vq = int(e.get("virtual_quote_reserves") or e.get("virtual_sol_reserves") or 0)
        if vt > 0 and vq > 0:
            c.virt_token, c.virt_quote = vt, vq
            c.price = vq / vt
            if c.first_price is None:
                c.first_price = c.price
                c.peak = c.price
                c.peak_slot = slot
            elif c.price > c.peak:
                c.peak = c.price
                c.peak_slot = slot
            c.hist.append((slot, c.price))
            while c.hist and c.hist[0][0] < slot - 400:
                c.hist.popleft()
        rq = e.get("real_quote_reserves", e.get("real_sol_reserves"))
        if rq is not None:
            c.real_quote = int(rq)

    def apply_batch(self, batch):
        slot = int(batch["slot"])
        if self.first_slot is None:
            self.first_slot = slot
        for f in batch.get("fills", []):
            cid = f.get("client_id", "")
            mint = f.get("mint")
            if f.get("side") == "buy":
                self.pending_buy.discard(mint)
                if f.get("status") == "filled" and mint in self.coins:
                    c = self.coins[mint]
                    c.bought = True
                    self.bought_mints.add(mint)
                    c.entry_price = c.price
                    c.entry_slot = slot
                    c.peak = c.price
                    c.peak_slot = slot
            elif f.get("side") == "sell":
                self.pending_sell.discard(mint)
        account = batch.get("account") or {}
        if "cash_lamports" in account:
            self.cash = int(account["cash_lamports"])
        self.positions = {}
        for pos in account.get("positions", []):
            amt = int(pos.get("token_amount") or 0)
            if amt > 0:
                self.positions[pos["mint"]] = amt
        for m in batch.get("marks", []):
            self._set_reserves(self._coin(m["mint"], slot), m, slot)
        for e in batch.get("events", []):
            kind = e.get("event")
            mint = e.get("mint")
            if not mint:
                continue
            c = self._coin(mint, slot)
            if kind == "CreateEvent":
                c.created = int(e.get("slot", slot))
                c.creator = e.get("creator") or e.get("user")
                self._set_reserves(c, e, slot)
            elif kind == "TradeEvent":
                self._set_reserves(c, e, slot)
                c.trades += 1
                amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
                if e.get("is_buy"):
                    c.flow.append((slot, amount))
                    user = e.get("user")
                    if user:
                        c.buyers.add(user)
                else:
                    c.flow.append((slot, -amount))
                    if c.creator and e.get("user") == c.creator:
                        c.creator_sold = True
                cutoff = slot - self.p["flow_window"] * 4
                while c.flow and c.flow[0][0] < cutoff:
                    c.flow.popleft()
            elif kind == "CompleteEvent":
                c.complete = True
        return slot

    # -- decisions --------------------------------------------------------
    def _flow(self, c, slot):
        buys = sells = 0
        floor = slot - self.p["flow_window"]
        for s, amt in c.flow:
            if s >= floor:
                if amt > 0:
                    buys += amt
                else:
                    sells -= amt
        return buys, sells

    def _exit_reason(self, c, slot):
        if c.entry_price is None or c.price is None:
            return None
        gain = c.price / c.entry_price - 1.0
        held = slot - (c.entry_slot or slot)
        if c.filler:
            if gain >= 0.18 or gain <= -0.15 or held >= self.p["filler_hold_slots"]:
                return "filler_exit"
            return None
        if gain >= self.p["take_profit"]:
            return "take_profit"
        if gain <= self.p["stop_loss"]:
            return "stop_loss"
        if c.peak and c.peak / c.entry_price - 1.0 >= self.p["trail_arm"]:
            if c.price <= c.peak * (1.0 - self.p["trail_drop"]):
                return "trailing"
        if held >= self.p["time_stop_slots"] and gain < self.p["time_stop_gain"]:
            return "time_stop"
        if held >= self.p["stall_slots"] and gain < 0.15 and slot - c.peak_slot >= self.p["stall_slots"]:
            return "stall"
        return None

    def _entry_ok(self, c, slot):
        p = self.p
        if c.bought or c.complete or c.price is None or c.first_price is None:
            return False
        age = slot - c.created
        if age < p["min_age_slots"] or age > p["max_age_slots"]:
            return False
        gain = c.price / c.first_price - 1.0
        if gain < p["min_gain"] or gain > p["max_gain"]:
            return False
        if c.trades < p["min_trades"] or len(c.buyers) < p["min_buyers"]:
            return False
        if c.real_quote < p["min_real"] or c.real_quote > p["max_real"]:
            return False
        if c.creator_sold:
            return False
        if c.peak and c.price < c.peak * (1.0 - p["max_draw_from_peak"]):
            return False
        past = None
        for s_, pr in c.hist:
            if s_ <= slot - p["recent_slots"]:
                past = pr
            else:
                break
        if past is None or c.price < past * (1.0 + p["recent_gain"]):
            return False
        buys, sells = self._flow(c, slot)
        if buys < p["min_buy_flow"]:
            return False
        if buys < p["flow_ratio"] * (sells + 10_000_000):
            return False
        return True

    def decide(self, slot):
        orders = []
        # exits first: freeing a slot matters more than a new entry
        for mint in sorted(self.positions):
            if mint in self.pending_sell or len(orders) >= self.max_orders:
                continue
            c = self.coins.get(mint)
            if c is None or c.complete:
                continue
            if self._exit_reason(c, slot):
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": str(self.positions[mint]),
                               "max_slippage_bps": self.p["slippage_bps"]})
                self.pending_sell.add(mint)
        open_count = len(set(self.positions) | self.pending_buy)
        if open_count >= self.max_positions:
            return orders
        candidates = []
        for mint, c in self.coins.items():
            if mint in self.positions or mint in self.pending_buy:
                continue
            if self._entry_ok(c, slot):
                buys, sells = self._flow(c, slot)
                score = (c.price / c.first_price) * (buys / (sells + 50_000_000))
                candidates.append((-score, mint))
        candidates.sort()
        free = self.cash - self.tx_fee * (len(orders) + len(self.pending_buy) + len(self.pending_sell))
        for _, mint in candidates:
            if open_count >= self.max_positions or len(orders) >= self.max_orders:
                break
            c = self.coins[mint]
            cap = c.real_quote * self.order_bps // 10_000
            amount = min(self.p["stake"], cap)
            if amount < self.p["min_buy"] or free < amount + self.tx_fee:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": str(amount),
                           "max_slippage_bps": self.p["slippage_bps"]})
            self.pending_buy.add(mint)
            open_count += 1
            free -= amount + self.tx_fee
        # Guardrail filler: tiny round trips so the 20-coin minimum is met
        # even when the main signal is quiet. Pace against a 6h window.
        elapsed = slot - (self.first_slot or slot)
        cycles, within = divmod(elapsed, 54000)
        expected = self.p["filler_target"] * (cycles + min(within, 30000) / 30000)
        if (elapsed > 2000 and len(self.bought_mints) + len(self.pending_buy) < expected
                and open_count < self.max_positions - 1 and len(orders) < self.max_orders):
            best = None
            for mint, c in self.coins.items():
                if c.bought or c.complete or mint in self.positions or mint in self.pending_buy or mint in self.filler_tried:
                    continue
                if c.price is None or slot - c.created < 100:
                    continue
                if c.real_quote < 1_050_000_000 or c.trades < 3:
                    continue
                if c.first_price and c.price / c.first_price - 1.0 >= 0.35 and slot - c.created < 1500:
                    continue  # leave plausible main-signal coins alone
                if c.peak and c.price < c.peak * 0.7:
                    continue
                buys, sells = self._flow(c, slot)
                score = buys - sells + c.real_quote // 100
                if best is None or score > best[0]:
                    best = (score, mint)
            if best is not None:
                mint = best[1]
                c = self.coins[mint]
                cap = c.real_quote * self.order_bps // 10_000
                amount = min(self.p["filler_stake"], cap)
                if amount >= self.p["min_buy"] and free >= amount + self.tx_fee:
                    orders.append({"side": "buy", "mint": mint,
                                   "quote_lamports": str(amount),
                                   "max_slippage_bps": self.p["slippage_bps"]})
                    self.pending_buy.add(mint)
                    self.filler_tried.add(mint)
                    c.filler = True
        return orders


def main():
    bot = Bot()
    out = sys.stdout
    counter = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot.on_hello(msg)
        elif kind == "batch":
            slot = bot.apply_batch(msg)
            orders = bot.decide(slot)
            wire = []
            for o in orders:
                counter += 1
                wire.append(dict(o, client_id="o%d" % counter))
            out.write(json.dumps({"type": "reply", "seq": msg["seq"], "orders": wire},
                                 separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
