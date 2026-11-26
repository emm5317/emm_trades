"""Spike A: interactive replay on NautilusTrader 2.0.0rc9.

Questions this spike answers (see docs/adr/0003-interactive-replay.md for results):

1. Can BacktestEngine be stepped in time slices, keeping state between slices?
2. Can an order be injected from outside between slices, and when/at what price does it fill?
3. Is the result independent of how the timeline is sliced? (Required for deterministic
   rebuilds from the command log.)
4. What is the throughput, and what does slicing cost?
5. Does a wall-clock-paced controller hit 1x..1000x replay speeds?
6. Can data be fed in chunks (clear_data + add_data) without changing the result?

Synthetic data only; no Databento account yet. Run with:

    uv run python spikes/a_replay/spike_a.py            # full run
    uv run python spikes/a_replay/spike_a.py --quick    # smaller dataset
"""

from __future__ import annotations

import argparse
import hashlib
import queue
import random
import time
from dataclasses import dataclass

from nautilus_trader.backtest import BacktestEngine, BacktestEngineConfig
from nautilus_trader.common import LoggerConfig, LogLevel
from nautilus_trader.execution import FixedFeeModel
from nautilus_trader.model import (
    AccountType,
    Currency,
    Equity,
    InstrumentId,
    Money,
    OmsType,
    OrderSide,
    Price,
    Quantity,
    QuoteTick,
    Venue,
)
from nautilus_trader.trading import Strategy, StrategyConfig

NS = 1_000_000_000
USD = Currency.from_str("USD")
VENUE = Venue("XNAS")
# 2023-11-14 14:30:00 UTC = 09:30 ET, a regular session open.
SESSION_OPEN = 1_699_972_200 * NS
SESSION_SECS = int(6.5 * 3600)


# --------------------------------------------------------------------------------------
# Synthetic data
# --------------------------------------------------------------------------------------


def make_equity(symbol: str) -> Equity:
    iid = InstrumentId.from_str(f"{symbol}.XNAS")
    return Equity(iid, iid.symbol, USD, 2, Price.from_str("0.01"), 0, 0)


def make_quotes(
    instruments: list[Equity], quotes_per_sec: float, secs: int, seed: int = 7
) -> list[QuoteTick]:
    """Random-walk top-of-book quotes, evenly spaced per instrument, 1-cent spread."""
    rng = random.Random(seed)
    out: list[QuoteTick] = []
    step_ns = int(NS / quotes_per_sec)
    n = int(secs * quotes_per_sec)
    size = Quantity.from_int(100)
    for k, inst in enumerate(instruments):
        mid_cents = 40_000 + 1_000 * k
        offset = k * 997  # de-align instruments so timestamps interleave
        for i in range(n):
            mid_cents += rng.choice((-1, 0, 0, 1))
            ts = SESSION_OPEN + offset + i * step_ns
            out.append(
                QuoteTick(
                    inst.id,
                    Price(mid_cents / 100, 2),
                    Price((mid_cents + 1) / 100, 2),
                    size,
                    size,
                    ts,
                    ts,
                )
            )
    out.sort(key=lambda q: q.ts_init)
    return out


# --------------------------------------------------------------------------------------
# ManualTrader: turns externally queued commands into orders
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Cmd:
    ts: int  # simulated time the user issued the command
    instrument_id: InstrumentId
    side: OrderSide
    qty: int


class ManualTrader(Strategy):
    """Accepts commands from outside the engine.

    Commands are submitted *between* slices by the controller (``submit_now``). A thread-safe
    queue is also drained on every quote so a command can be applied mid-slice if needed.
    """

    def __init__(self, subscribe: list[InstrumentId]) -> None:
        super().__init__(StrategyConfig(order_id_tag="001", log_events=False, log_commands=False))
        self._subscribe = subscribe
        self.inbox: queue.Queue[Cmd] = queue.Queue()
        self.quotes_seen = 0
        self.fills: list[tuple[int, str, str, str, str]] = []

    def on_start(self) -> None:
        for iid in self._subscribe:
            self.subscribe_quotes(iid)

    def on_quote(self, quote: QuoteTick) -> None:
        self.quotes_seen += 1
        while not self.inbox.empty():
            self.submit_now(self.inbox.get_nowait())

    def submit_now(self, cmd: Cmd) -> None:
        order = self.order_factory.market(cmd.instrument_id, cmd.side, Quantity.from_int(cmd.qty))
        self.submit_order(order)

    def on_order_filled(self, event) -> None:  # noqa: ANN001
        self.fills.append(
            (
                event.ts_event,
                str(event.instrument_id),
                str(event.order_side),
                str(event.last_px),
                str(event.last_qty),
            )
        )


# --------------------------------------------------------------------------------------
# Engine helpers
# --------------------------------------------------------------------------------------


def build_engine(
    instruments: list[Equity], data: list[QuoteTick] | None, subscribe: list[InstrumentId]
) -> tuple[BacktestEngine, ManualTrader]:
    engine = BacktestEngine(BacktestEngineConfig(logging=LoggerConfig(stdout_level=LogLevel.ERROR)))
    engine.add_venue(
        VENUE,
        OmsType.NETTING,
        AccountType.CASH,
        [Money(1_000_000, USD)],
        fee_model=FixedFeeModel(Money(0, USD)),
    )
    for inst in instruments:
        engine.add_instrument(inst)
    if data is not None:
        engine.add_data(data)
    trader = ManualTrader(subscribe)
    engine.add_strategy(trader)
    return engine, trader


def run_sliced(
    engine: BacktestEngine,
    trader: ManualTrader,
    start: int,
    end: int,
    slice_ns: int,
    commands: list[Cmd],
) -> int:
    """Advance [start, end] in slices; submit each command at the first slice boundary at or
    after its timestamp. Commands are also boundaries, so slicing never moves them."""
    pending = sorted(commands, key=lambda c: c.ts)
    t = start
    slices = 0
    while t <= end:
        nxt = min(t + slice_ns, end + 1)
        if pending and pending[0].ts < nxt:
            nxt = max(pending[0].ts, t + 1)
        engine.run(start=t, end=nxt - 1, streaming=True)
        slices += 1
        while pending and pending[0].ts <= nxt - 1:
            trader.submit_now(pending.pop(0))
        t = nxt
    return slices


def ledger_digest(engine: BacktestEngine, trader: ManualTrader) -> tuple[str, str]:
    acct = engine.cache.account_for_venue(VENUE)
    balance = str(acct.balance_total(USD))
    h = hashlib.sha256(repr((trader.fills, balance)).encode()).hexdigest()[:16]
    return h, balance


def scripted_commands(instruments: list[Equity], secs: int, n: int, seed: int = 11) -> list[Cmd]:
    rng = random.Random(seed)
    cmds = []
    for _ in range(n):
        inst = rng.choice(instruments)
        ts = SESSION_OPEN + rng.randrange(1, secs * NS)
        cmds.append(Cmd(ts, inst.id, rng.choice((OrderSide.BUY, OrderSide.SELL)), 100))
    return sorted(cmds, key=lambda c: c.ts)


# --------------------------------------------------------------------------------------
# Experiments
# --------------------------------------------------------------------------------------


def exp_injection(instruments: list[Equity]) -> None:
    print("\n== E1/E2: slice stepping + order injection between slices ==")
    inst = instruments[0]
    data = make_quotes([inst], quotes_per_sec=1, secs=100)
    engine, trader = build_engine([inst], data, [inst.id])
    t0 = SESSION_OPEN
    cmd_ts = t0 + 39 * NS + 500_000_000  # user clicks at 39.5s, between quotes
    run_sliced(
        engine, trader, t0, t0 + 100 * NS, 10 * NS, [Cmd(cmd_ts, inst.id, OrderSide.BUY, 10)]
    )
    fill_ts, _, side, px, qty = trader.fills[0]
    quote_at_fill = next(q for q in data if q.ts_init == fill_ts)
    print(f"  quotes seen: {trader.quotes_seen} of {len(data)} (state kept across slices)")
    print(f"  command at +{(cmd_ts - t0) / NS:.1f}s -> filled at +{(fill_ts - t0) / NS:.1f}s")
    print(f"  {side} {qty} @ {px}; ask at that quote = {quote_at_fill.ask_price}")
    engine.dispose()


def exp_determinism(instruments: list[Equity], data: list[QuoteTick], secs: int) -> None:
    print("\n== E3: slice invariance (same commands, different slicing) ==")
    cmds = scripted_commands(instruments, secs, n=40)
    end = SESSION_OPEN + secs * NS
    results = {}
    for label, slice_ns in [
        ("unsliced", secs * NS + 1),
        ("60s", 60 * NS),
        ("1s", NS),
        ("137ms", 137_000_000),
    ]:
        engine, trader = build_engine(instruments, data, [])
        t = time.perf_counter()
        slices = run_sliced(engine, trader, SESSION_OPEN, end, slice_ns, cmds)
        dt = time.perf_counter() - t
        digest, bal = ledger_digest(engine, trader)
        results[label] = digest
        print(
            f"  {label:>9}: {slices:>7} slices, {len(trader.fills)} fills, "
            f"balance {bal}, digest {digest}, {dt:.2f}s"
        )
        engine.dispose()
    print(f"  identical across slicings: {len(set(results.values())) == 1}")


def exp_chunked(instruments: list[Equity], data: list[QuoteTick], secs: int) -> None:
    print("\n== E6: chunked data feed (clear_data + add_data between streaming runs) ==")
    cmds = scripted_commands(instruments, secs, n=40)
    end = SESSION_OPEN + secs * NS

    engine, trader = build_engine(instruments, data, [])
    run_sliced(engine, trader, SESSION_OPEN, end, 60 * NS, cmds)
    ref, _ = ledger_digest(engine, trader)
    engine.dispose()

    engine, trader = build_engine(instruments, None, [])
    chunk_secs = 15 * 60
    pending = list(cmds)
    for c0 in range(0, secs, chunk_secs):
        lo, hi = SESSION_OPEN + c0 * NS, SESSION_OPEN + min(c0 + chunk_secs, secs) * NS
        engine.clear_data()
        engine.add_data([q for q in data if lo <= q.ts_init < hi])
        mine = [c for c in pending if c.ts < hi]
        pending = pending[len(mine) :]
        run_sliced(engine, trader, lo, min(hi - 1, end), 60 * NS, mine)
    got, _ = ledger_digest(engine, trader)
    engine.dispose()
    print(f"  in-memory digest {ref}, chunked digest {got}, identical: {ref == got}")


def exp_throughput(instruments: list[Equity], data: list[QuoteTick], secs: int) -> None:
    print("\n== E4: throughput and slicing overhead ==")
    end = SESSION_OPEN + secs * NS
    n = len(data)
    rate = n / secs
    print(f"  dataset: {n:,} quotes over {secs / 3600:.1f}h sim = {rate:.0f} quotes/s of sim time")
    for subscribed in (False, True):
        for label, slice_ns in [("unsliced", secs * NS + 1), ("1s", NS), ("100ms", NS // 10)]:
            subs = [i.id for i in instruments] if subscribed else []
            engine, trader = build_engine(instruments, data, subs)
            t = time.perf_counter()
            slices = run_sliced(engine, trader, SESSION_OPEN, end, slice_ns, [])
            dt = time.perf_counter() - t
            per_slice_us = dt / slices * 1e6 if slices > 1 else float("nan")
            print(
                f"  python on_quote={'yes' if subscribed else 'no ':>3}  slice={label:>9}: "
                f"{dt:6.2f}s wall, {n / dt:>10,.0f} quotes/s, {secs / dt:>7,.0f}x real time, "
                f"{per_slice_us:7.1f} us/slice"
            )
            engine.dispose()


def exp_paced(instruments: list[Equity], data: list[QuoteTick]) -> None:
    print("\n== E5: wall-clock paced controller (play / speed / pause) ==")
    tick = 0.05  # controller wakes every 50 ms of wall time
    engine, trader = build_engine(instruments, data, [])
    sim_t = SESSION_OPEN
    for speed, wall_secs in [(1, 1.0), (10, 1.0), (100, 1.0), (1000, 1.0), (0, 0.5), (1000, 1.0)]:
        wall_start = time.perf_counter()
        sim_start = sim_t
        lag_max = 0.0
        last_advance = wall_start
        next_wake = wall_start
        while (now := time.perf_counter()) - wall_start < wall_secs:
            if speed:
                target = sim_start + int((now - wall_start) * speed * NS)
                if target > sim_t:
                    engine.run(start=sim_t, end=target - 1, streaming=True)
                    sim_t = target
                last_advance = now
                lag_max = max(lag_max, time.perf_counter() - now)
            next_wake += tick
            time.sleep(max(0.0, next_wake - time.perf_counter()))
        # Measure against the last advance so the final sleep tick does not skew the ratio.
        achieved = (sim_t - sim_start) / NS / max(last_advance - wall_start, 1e-9)
        label = "paused" if speed == 0 else f"{speed}x"
        print(
            f"  {label:>6}: sim advanced {(sim_t - sim_start) / NS:8.1f}s in {wall_secs}s wall "
            f"-> {achieved:7.1f}x achieved, worst step {lag_max * 1000:5.1f} ms"
        )
    engine.dispose()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()

    symbols = ["SPY", "QQQ", "AAPL", "NVDA", "TSLA", "MSFT", "AMZN", "META", "GOOGL", "AMD"]
    instruments = [make_equity(s) for s in symbols]
    secs = 3600 if args.quick else SESSION_SECS
    qps = 2 if args.quick else 5

    t = time.perf_counter()
    data = make_quotes(instruments, quotes_per_sec=qps, secs=secs)
    print(f"generated {len(data):,} synthetic quotes in {time.perf_counter() - t:.1f}s (Python)")

    exp_injection(instruments)
    exp_determinism(instruments, data, secs)
    exp_chunked(instruments, data, secs)
    exp_throughput(instruments, data, secs)
    exp_paced(instruments, data)


if __name__ == "__main__":
    main()
