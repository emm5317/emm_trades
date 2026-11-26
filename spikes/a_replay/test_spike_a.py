"""Regression guard for the Spike A findings: rerun on every engine version bump."""

from spike_a import (
    NS,
    SESSION_OPEN,
    Cmd,
    OrderSide,
    build_engine,
    ledger_digest,
    make_equity,
    make_quotes,
    run_sliced,
    scripted_commands,
)


def test_order_between_slices_fills_at_next_quote_ask() -> None:
    inst = make_equity("SPY")
    data = make_quotes([inst], quotes_per_sec=1, secs=100)
    engine, trader = build_engine([inst], data, [inst.id])
    cmd = Cmd(SESSION_OPEN + 39 * NS + NS // 2, inst.id, OrderSide.BUY, 10)
    run_sliced(engine, trader, SESSION_OPEN, SESSION_OPEN + 100 * NS, 10 * NS, [cmd])
    fill_ts, _, _, px, _ = trader.fills[0]
    assert fill_ts == SESSION_OPEN + 40 * NS
    assert px == str(next(q for q in data if q.ts_init == fill_ts).ask_price)
    engine.dispose()


def test_result_is_independent_of_slicing() -> None:
    insts = [make_equity(s) for s in ("SPY", "QQQ", "AAPL")]
    secs = 600
    data = make_quotes(insts, quotes_per_sec=2, secs=secs)
    cmds = scripted_commands(insts, secs, n=20)
    digests = set()
    for slice_ns in (secs * NS + 1, 60 * NS, NS, 137_000_000):
        engine, trader = build_engine(insts, data, [])
        run_sliced(engine, trader, SESSION_OPEN, SESSION_OPEN + secs * NS, slice_ns, cmds)
        digests.add(ledger_digest(engine, trader)[0])
        engine.dispose()
    assert len(digests) == 1


def _fill_with_other_instrument(other_first: bool) -> tuple[int, str]:
    from nautilus_trader.model import Price, Quantity, QuoteTick

    a, b = make_equity("AAA"), make_equity("BBB")
    size = Quantity.from_int(100)
    data = []
    for i in range(10):
        ts = SESSION_OPEN + i * NS
        qa = QuoteTick(a.id, Price(100 + i, 2), Price(100.01 + i, 2), size, size, ts, ts)
        qb = QuoteTick(b.id, Price(50, 2), Price(50.01, 2), size, size, ts, ts)
        data += [qb, qa] if other_first else [qa, qb]
    engine, trader = build_engine([a, b], data, [])
    cmd = Cmd(SESSION_OPEN + 5 * NS, a.id, OrderSide.BUY, 1)
    run_sliced(engine, trader, SESSION_OPEN, SESSION_OPEN + 10 * NS, 100 * NS, [cmd])
    engine.dispose()
    return (trader.fills[0][0] - SESSION_OPEN) // NS, trader.fills[0][3]


def test_fill_timing_rule() -> None:
    """Order issued at T: processed with the first event of the first timestamp > T, matched
    against its instrument's book at that moment (found in Spike B)."""
    assert _fill_with_other_instrument(other_first=False) == (6, "106.01")  # own quote first
    assert _fill_with_other_instrument(other_first=True) == (6, "105.01")  # previous quote
