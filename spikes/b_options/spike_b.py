"""Spike B: US equity options at expiry on NautilusTrader 2.0.0rc9.

Questions (results in spikes/b_options/README.md and docs/adr/0005-option-lifecycle.md):

1. What does the built-in expiry settlement do for equity options: cash or shares, and at
   what price? And for index options?
2. Do long calls, long puts, short puts and covered calls end up with the right shares and cash?
3. What do cash and margin accounts allow (selling a cash-secured put or a covered call)?
4. What does settlement need from the data (underlying trades vs quotes; one venue vs two)?
5. Does settlement stay deterministic when the replay is sliced across the expiry?
6. Can early exercise or assignment be done without forking Nautilus?

Synthetic data only. Run with:

    uv run python spikes/b_options/spike_b.py
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from nautilus_trader.backtest import BacktestEngine, BacktestEngineConfig, SimulationModule
from nautilus_trader.common import LoggerConfig, LogLevel
from nautilus_trader.execution import FixedFeeModel
from nautilus_trader.model import (
    AccountType,
    AggressorSide,
    AssetClass,
    Currency,
    Equity,
    IndexInstrument,
    IndexPriceUpdate,
    InstrumentClose,
    InstrumentCloseType,
    InstrumentId,
    Money,
    OmsType,
    OptionContract,
    OptionKind,
    OrderSide,
    Price,
    PriceType,
    Quantity,
    QuoteTick,
    Symbol,
    TradeId,
    TradeTick,
    Venue,
)
from nautilus_trader.trading import Strategy, StrategyConfig

NS = 1_000_000_000
USD = Currency.from_str("USD")
# Friday 2023-11-17 (monthly expiry). 09:30 ET = 14:30 UTC; expiry 16:00 ET.
SESSION_OPEN = 1_700_231_400 * NS
SESSION_SECS = 23_400
EXPIRY = SESSION_OPEN + SESSION_SECS * NS
DECAY_START = 19_800  # 15:00 ET: underlying starts moving toward its close; time value decays
CENT = Decimal("0.01")
DESK_LEAD_SECS = 120  # expiry desk runs at 15:58 ET


def cents(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


# --------------------------------------------------------------------------------------
# Instruments
# --------------------------------------------------------------------------------------


@dataclass
class Universe:
    underlying: Equity | IndexInstrument
    options: dict[str, OptionContract]
    venues: list[Venue]

    @property
    def all(self) -> list:
        return [self.underlying, *self.options.values()]


def build_universe(split_venues: bool = False, index: bool = False) -> Universe:
    opt_venue = "OPRA" if split_venues else "SIM"
    und_venue = "XNAS" if split_venues else "SIM"
    if index:
        und_id = InstrumentId.from_str(f"SPX.{und_venue}")
        underlying = IndexInstrument(
            und_id, und_id.symbol, USD, 2, 0, Price.from_str("0.01"), Quantity.from_int(1), 0, 0
        )
        root, strikes = "SPX", {"C": ("C04500000", OptionKind.CALL, "4500.00")}
        asset_class = AssetClass.INDEX
    else:
        und_id = InstrumentId.from_str(f"SPY.{und_venue}")
        underlying = Equity(und_id, und_id.symbol, USD, 2, Price.from_str("0.01"), 0, 0)
        root = "SPY"
        strikes = {
            "C450": ("C00450000", OptionKind.CALL, "450.00"),
            "P440": ("P00440000", OptionKind.PUT, "440.00"),
        }
        asset_class = AssetClass.EQUITY
    options = {}
    for key, (suffix, kind, strike) in strikes.items():
        raw = f"{root}231117{suffix}"
        oid = InstrumentId.from_str(f"{raw}.{opt_venue}")
        options[key] = OptionContract(
            oid,
            Symbol(raw),
            asset_class,
            root,
            kind,
            Price.from_str(strike),
            USD,
            SESSION_OPEN - 30 * 86_400 * NS,  # activation
            EXPIRY,
            2,
            Price.from_str("0.01"),
            Quantity.from_int(100),  # multiplier
            Quantity.from_int(1),  # lot size
            0,
            0,
        )
    venues = sorted({Venue(und_venue), Venue(opt_venue)}, key=str)
    return Universe(underlying, options, venues)


# --------------------------------------------------------------------------------------
# Synthetic expiry-day data
# --------------------------------------------------------------------------------------


def underlying_px(t: int, s_open: Decimal, s_close: Decimal) -> Decimal:
    if t <= DECAY_START:
        return s_open
    frac = Decimal(min(t, SESSION_SECS) - DECAY_START) / Decimal(SESSION_SECS - DECAY_START)
    return cents(s_open + (s_close - s_open) * frac)


def time_value(t: int) -> Decimal:
    if t <= DECAY_START:
        return Decimal("2.00")
    frac = Decimal(SESSION_SECS - t) / Decimal(SESSION_SECS - DECAY_START)
    return cents(Decimal("2.00") * frac)


def make_day(
    uni: Universe,
    s_open: Decimal,
    s_close: Decimal,
    underlying_trades: bool = True,
    extra: list | None = None,
) -> list:
    """One quote per minute for every instrument, 09:30-16:00 ET.

    The underlying also prints a trade each minute at its mid; the 16:00:00 trade stands in
    for the official closing price, which is what decides exercise.
    """
    data: list = []
    size = Quantity.from_int(1_000)
    is_index = isinstance(uni.underlying, IndexInstrument)
    for t in range(0, SESSION_SECS + 1, 60):
        ts = SESSION_OPEN + t * NS
        s = underlying_px(t, s_open, s_close)
        if is_index:
            data.append(IndexPriceUpdate(uni.underlying.id, Price(float(s), 2), ts, ts))
        else:
            data.append(
                QuoteTick(
                    uni.underlying.id,
                    Price(float(s - CENT), 2),
                    Price(float(s + CENT), 2),
                    size,
                    size,
                    ts,
                    ts,
                )
            )
            if underlying_trades:
                data.append(
                    TradeTick(
                        uni.underlying.id,
                        Price(float(s), 2),
                        Quantity.from_int(100),
                        AggressorSide.NO_AGGRESSOR,
                        TradeId(f"T{t}"),
                        ts,
                        ts,
                    )
                )
        if t == SESSION_SECS:
            continue  # options stop quoting at the bell
        for opt in uni.options.values():
            k = Decimal(str(opt.strike_price))
            intrinsic = (
                max(s - k, Decimal(0))
                if opt.option_kind == OptionKind.CALL
                else max(k - s, Decimal(0))
            )
            mid = intrinsic + time_value(t)
            bid = max(mid - Decimal("0.02"), CENT)
            ask = mid + Decimal("0.03")
            data.append(
                QuoteTick(
                    opt.id,
                    Price(float(bid), 2),
                    Price(float(ask), 2),
                    Quantity.from_int(100),
                    Quantity.from_int(100),
                    ts,
                    ts,
                )
            )
    data.extend(extra or [])
    return data


# --------------------------------------------------------------------------------------
# Our extensions: a dividend SimulationModule and a pre-expiry "expiry desk"
# --------------------------------------------------------------------------------------


class DividendModule(SimulationModule):
    """Credits a cash dividend to open long positions (debits shorts) once, on the ex-date.

    SimulationModules can only return cash adjustments, which is exactly what a dividend is.
    """

    def __init__(self, instrument_id: InstrumentId, ex_ts: int, per_share: Decimal) -> None:
        self.instrument_id = instrument_id
        self.ex_ts = ex_ts
        self.per_share = per_share
        self.paid: list[Money] = []

    def process(self, ts_now: int, ctx) -> list[Money]:  # noqa: ANN001
        if self.paid or ts_now < self.ex_ts:
            return []  # completed batch, nothing to apply
        amount = Decimal(0)
        for pos in ctx.positions:
            if pos.instrument_id == self.instrument_id:
                amount += Decimal(str(pos.signed_qty)) * self.per_share
        self.paid = [Money(float(amount), USD)] if amount else [Money(0, USD)]
        return [self.paid[0]] if amount else []

    def acknowledge(self, outcomes) -> None:  # noqa: ANN001
        pass

    def log_diagnostics(self) -> None:
        pass

    def reset(self) -> None:
        self.paid = []

    def pre_process(self, data) -> None:  # noqa: ANN001
        pass


def expiry_desk(engine: BacktestEngine, trader: Trader, uni: Universe, ts: int) -> list[str]:
    """Broker-style pre-expiry check for a cash account, run shortly before the bell.

    Closes in-the-money long options that cannot be settled: calls the account cannot pay
    for, and puts that would create short stock. Without this the engine either raises
    (negative cash) or delivers short stock into a cash account.
    """
    actions = []
    und = uni.underlying.id
    last = engine.cache.price(und, PriceType.LAST)
    if last is None:
        return actions
    spot = Decimal(str(last))
    acct = engine.cache.account_for_venue(uni.venues[0])
    cash = Decimal(str(acct.balance_total(USD).as_decimal()))
    shares = sum(
        Decimal(str(p.signed_qty)) for p in engine.cache.positions_open() if p.instrument_id == und
    )
    for opt in uni.options.values():
        if opt.expiration_ns != EXPIRY:
            continue
        for pos in engine.cache.positions_open():
            if pos.instrument_id != opt.id or not pos.is_long:
                continue
            k = Decimal(str(opt.strike_price))
            qty = Decimal(str(pos.quantity))
            deliver = qty * Decimal(str(opt.multiplier))
            itm = spot > k if opt.option_kind == OptionKind.CALL else spot < k
            if not itm:
                continue
            if opt.option_kind == OptionKind.CALL and cash < k * deliver:
                reason = f"needs {k * deliver} cash, has {cash}"
            elif opt.option_kind == OptionKind.PUT and shares < deliver:
                reason = f"would deliver {deliver} shares, holds {shares}"
            else:
                continue
            trader.submit(opt.id, OrderSide.SELL, int(qty))
            actions.append(f"desk: sell to close {int(qty)} {opt.id} ({reason})")
    return actions


# --------------------------------------------------------------------------------------
# Trader and harness
# --------------------------------------------------------------------------------------


class Trader(Strategy):
    def __init__(self) -> None:
        super().__init__(StrategyConfig(order_id_tag="001", log_events=False, log_commands=False))
        self.fills: list[tuple] = []
        self.problems: list[str] = []

    def submit(self, instrument_id: InstrumentId, side: OrderSide, qty: int) -> None:
        self.submit_order(self.order_factory.market(instrument_id, side, Quantity.from_int(qty)))

    def on_order_filled(self, e) -> None:  # noqa: ANN001
        order = self.cache.order(e.client_order_id)
        tags = ",".join(order.tags or []) if order is not None and order.tags else ""
        self.fills.append(
            (
                (e.ts_event - SESSION_OPEN) // NS,
                str(e.instrument_id),
                str(e.order_side),
                str(e.last_qty),
                str(e.last_px),
                tags,
            )
        )

    def on_order_rejected(self, e) -> None:  # noqa: ANN001
        self.problems.append(f"REJECTED {e.client_order_id}: {e.reason}")

    def on_order_denied(self, e) -> None:  # noqa: ANN001
        self.problems.append(f"DENIED {e.client_order_id}: {e.reason}")


@dataclass
class Scenario:
    name: str
    account: AccountType
    s_close: str
    commands: list[tuple[int, str, OrderSide, int]]  # (secs after open, key, side, qty)
    expect_cash: str | None = None
    expect_positions: dict[str, tuple[str, int, str]] = field(default_factory=dict)
    start_cash: int = 100_000
    s_open: str = "450.00"
    underlying_trades: bool = True
    split_venues: bool = False
    index: bool = False
    early_close: tuple[int, str, str] | None = None  # (secs after open, key, close price)
    slice_secs: int | None = None
    expiry_desk: bool = False
    dividend: tuple[int, str] | None = None  # (secs after open of ex-date, $ per share)
    note: str = ""


@dataclass
class Outcome:
    fills: list[tuple]
    problems: list[str]
    positions: dict[str, tuple[str, int, str]]
    cash: dict[str, str]
    digest: str
    error: str | None = None


def run_scenario(sc: Scenario) -> Outcome:
    uni = build_universe(sc.split_venues, sc.index)
    keys = {"U": uni.underlying.id} | {k: o.id for k, o in uni.options.items()}
    extra = []
    if sc.early_close:
        t, key, px = sc.early_close
        ts = SESSION_OPEN + t * NS
        extra.append(
            InstrumentClose(
                keys[key], Price.from_str(px), InstrumentCloseType.CONTRACT_EXPIRED, ts, ts
            )
        )
    data = make_day(uni, Decimal(sc.s_open), Decimal(sc.s_close), sc.underlying_trades, extra)

    engine = BacktestEngine(BacktestEngineConfig(logging=LoggerConfig(stdout_level=LogLevel.ERROR)))
    modules = []
    if sc.dividend:
        ex_t, per_share = sc.dividend
        modules.append(
            DividendModule(uni.underlying.id, SESSION_OPEN + ex_t * NS, Decimal(per_share))
        )
    for venue in uni.venues:
        engine.add_venue(
            venue,
            OmsType.NETTING,
            sc.account,
            [Money(sc.start_cash, USD)],
            fee_model=FixedFeeModel(Money(0, USD)),
            modules=modules or None,
        )
    for inst in uni.all:
        engine.add_instrument(inst)
    engine.add_data(data)
    trader = Trader()
    engine.add_strategy(trader)

    # Step through the day, cutting a slice at every command (as the replay controller does)
    # and continuing an hour past expiry so the settlement timer fires.
    end = EXPIRY + 3600 * NS
    step = (sc.slice_secs or SESSION_SECS + 3600) * NS
    pending = sorted(sc.commands)
    # Orders fill on the first data point strictly after they are issued, so with one-minute
    # option quotes the desk must act by 15:58 to catch the final 15:59 quote.
    desk_ts = EXPIRY - DESK_LEAD_SECS * NS if sc.expiry_desk else None
    t = SESSION_OPEN - NS
    error = None
    try:
        while t <= end:
            nxt = min(t + step, end + 1)
            if pending:
                nxt = min(nxt, max(SESSION_OPEN + pending[0][0] * NS, t + 1))
            if desk_ts is not None:
                nxt = min(nxt, max(desk_ts, t + 1))
            engine.run(start=t, end=nxt - 1, streaming=True)
            while pending and SESSION_OPEN + pending[0][0] * NS <= nxt - 1:
                _, key, side, qty = pending.pop(0)
                trader.submit(keys[key], side, qty)
            if desk_ts is not None and desk_ts <= nxt - 1:
                trader.problems.extend(expiry_desk(engine, trader, uni, desk_ts))
                desk_ts = None
            t = nxt
        engine.end()
    except RuntimeError as e:
        error = f"engine.run raised (slice from t={(t - SESSION_OPEN) // NS}s): {e}"

    inv = {str(v): k for k, v in keys.items()}
    positions = {
        inv[str(p.instrument_id)]: (
            str(p.side),
            int(p.quantity.as_double()),
            f"{Decimal(str(p.avg_px_open)):.2f}",
        )
        for p in engine.cache.positions_open()
    }
    cash = {}
    for venue in uni.venues:
        acct = engine.cache.account_for_venue(venue)
        cash[str(venue)] = str(acct.balance_total(USD)).replace(" USD", "")
    digest = hashlib.sha256(repr((trader.fills, positions, cash)).encode()).hexdigest()[:16]
    engine.dispose()
    return Outcome(trader.fills, trader.problems, positions, cash, digest, error)


# --------------------------------------------------------------------------------------
# Scenarios (expected values worked out by hand; zero fees; start cash 100,000)
#   Before 15:00 the underlying sits at 450.00 (bid 449.99 / ask 450.01) and both options
#   quote 1.98 / 2.03 (time value 2.00, no intrinsic). Commands at 10:00 (t=1800).
#
#   Fill timing (verified in this spike): an order issued at T is processed with the first
#   event of the first timestamp strictly after T, and matched against its instrument's book
#   at that moment. Each minute the SPY quote comes first, so an option order issued at
#   minute M fills (timestamped M+1) at the option's minute-M quote.
# --------------------------------------------------------------------------------------

BUY, SELL = OrderSide.BUY, OrderSide.SELL
T10 = 1800

SCENARIOS = [
    Scenario(
        "long call ITM -> exercised",
        AccountType.CASH,
        "452.37",
        [(T10, "C450", BUY, 1)],
        expect_cash="54797.00",  # 100000 - 2.03*100 - 450*100
        expect_positions={"U": ("LONG", 100, "450.00")},
    ),
    Scenario(
        "long call OTM -> expires worthless",
        AccountType.CASH,
        "447.00",
        [(T10, "C450", BUY, 1)],
        expect_cash="99797.00",  # 100000 - 203
    ),
    Scenario(
        "covered call ITM (cash acct) -> called away",
        AccountType.CASH,
        "452.37",
        [(T10, "U", BUY, 100), (T10 + 60, "C450", SELL, 1)],
        expect_cash="100197.00",  # -45001 (100 @ 450.01) + 198 + 45000
        note="Does a cash account let you sell a call against shares you own?",
    ),
    Scenario(
        "covered call ITM (margin acct) -> called away",
        AccountType.MARGIN,
        "452.37",
        [(T10, "U", BUY, 100), (T10 + 60, "C450", SELL, 1)],
        expect_cash="100197.00",
    ),
    Scenario(
        "cash-secured put ITM (cash acct) -> assigned",
        AccountType.CASH,
        "437.00",
        [(T10, "P440", SELL, 1)],
        expect_cash="56198.00",  # +198 - 440*100
        expect_positions={"U": ("LONG", 100, "440.00")},
        note="Does a cash account let you sell a put backed by cash?",
    ),
    Scenario(
        "short put ITM (margin acct) -> assigned",
        AccountType.MARGIN,
        "437.00",
        [(T10, "P440", SELL, 1)],
        expect_cash="56198.00",
        expect_positions={"U": ("LONG", 100, "440.00")},
    ),
    Scenario(
        "naked short call (cash acct)",
        AccountType.CASH,
        "447.00",
        [(T10, "C450", SELL, 1)],
        note="A real cash account must block this (unlimited risk).",
    ),
    Scenario(
        "long put ITM, no shares (cash acct)",
        AccountType.CASH,
        "437.00",
        [(T10, "P440", BUY, 1)],
        expect_cash="143797.00",  # -203 + 440*100; leaves short 100 shares
        expect_positions={"U": ("SHORT", 100, "440.00")},
        note="Real brokers would not create short stock in a cash account.",
    ),
    Scenario(
        "long call ITM, not enough cash to exercise",
        AccountType.CASH,
        "452.37",
        [(T10, "C450", BUY, 1)],
        start_cash=10_000,
        expect_cash="-35203.00",  # 10000 - 203 - 45000, if the engine forces the delivery
        expect_positions={"U": ("LONG", 100, "450.00")},
        note="Real brokers auto-sell or exercise-by-exception; what does the engine do?",
    ),
    Scenario(
        "long call ITM, not enough cash (margin acct)",
        AccountType.MARGIN,
        "452.37",
        [(T10, "C450", BUY, 1)],
        start_cash=10_000,
        note="Margin accounts book stock at margin; what happens to balance and margin?",
    ),
    Scenario(
        "same, with expiry desk at 15:58",
        AccountType.CASH,
        "452.37",
        [(T10, "C450", BUY, 1)],
        start_cash=10_000,
        expiry_desk=True,
        # Desk at 15:58 sees last 452.29 (ITM, cash short). The order is processed with the
        # first 15:59 event (the SPY quote), against the option's 15:58 book:
        # intrinsic 2.29 + tv 0.07 = 2.36 mid -> bid 2.34
        expect_cash="10031.00",  # 10000 - 203 + 234
    ),
    Scenario(
        "long put ITM, no shares, with expiry desk",
        AccountType.CASH,
        "437.00",
        [(T10, "P440", BUY, 1)],
        expiry_desk=True,
        # Desk at 15:58 sees last 437.43 (ITM, no shares). Matched against the put's 15:58
        # book: intrinsic 2.57 + tv 0.07 = 2.64 mid -> bid 2.62
        expect_cash="100059.00",  # 100000 - 203 + 262
    ),
    Scenario(
        "dividend module: $1.50 ex-div at 12:00 on 100 shares",
        AccountType.CASH,
        "450.00",
        [(T10, "U", BUY, 100)],
        dividend=(9000, "1.50"),
        expect_cash="55149.00",  # 100000 - 45001 + 150
        expect_positions={"U": ("LONG", 100, "450.01")},
    ),
    Scenario(
        "quotes only, no underlying trades",
        AccountType.CASH,
        "452.37",
        [(T10, "C450", BUY, 1)],
        underlying_trades=False,
        note="Settlement needs the underlying's last trade price.",
    ),
    Scenario(
        "split venues (OPRA options, XNAS stock)",
        AccountType.CASH,
        "452.37",
        [(T10, "C450", BUY, 1)],
        split_venues=True,
        note="Which account gets debited and receives the shares?",
    ),
    Scenario(
        "sliced 1s across expiry (= long call ITM)",
        AccountType.CASH,
        "452.37",
        [(T10, "C450", BUY, 1)],
        slice_secs=1,
        expect_cash="54797.00",
        expect_positions={"U": ("LONG", 100, "450.00")},
    ),
    Scenario(
        "SPX index call ITM -> cash settled",
        AccountType.CASH,
        "4523.40",
        [(T10, "C", BUY, 1)],
        s_open="4500.00",
        index=True,
        expect_cash="102137.00",  # -203 + (4523.40 - 4500)*100
    ),
    Scenario(
        "early exercise via InstrumentClose at 11:00",
        AccountType.CASH,
        "455.00",
        [(T10, "C450", BUY, 2), (9000, "C450", BUY, 1)],
        s_open="455.00",
        early_close=(5400, "C450", "5.00"),
        # Buy 2 @ (5.00 intrinsic + 2.00 tv + 0.03) = 7.03 -> -1406; exercise 200 @ 450
        expect_cash="8594.00",  # 100000 - 1406 - 90000
        expect_positions={"U": ("LONG", 200, "450.00")},
        note="Workaround test: all contracts exercise; is the contract then closed to trading?",
    ),
]


def main() -> None:
    passed = 0
    for sc in SCENARIOS:
        out = run_scenario(sc)
        checks = []
        if sc.expect_cash is not None:
            got = next(iter(out.cash.values())) if len(out.cash) == 1 else None
            checks.append(got == sc.expect_cash)
        if sc.expect_cash is not None or sc.expect_positions:
            checks.append(out.positions == sc.expect_positions)
        verdict = "n/a" if not checks else ("PASS" if all(checks) else "DIFF")
        passed += verdict == "PASS"
        print(f"\n== {sc.name} [{sc.account.name}] -> {verdict}")
        if sc.note:
            print(f"   question: {sc.note}")
        for f in out.fills:
            print(f"   fill t={f[0]:>6}s {f[1]:<24} {f[2]:<4} {f[3]:>4} @ {f[4]:<8} {f[5]}")
        for p in out.problems:
            print(f"   {p}")
        if out.error:
            print(f"   ERROR {out.error}")
        print(f"   positions: {out.positions or '{}'}  expected: {sc.expect_positions or '{}'}")
        print(f"   cash: {out.cash}  expected: {sc.expect_cash}")
        print(f"   digest: {out.digest}")
    print(f"\n{passed} scenarios matched hand-worked expectations")


if __name__ == "__main__":
    main()
