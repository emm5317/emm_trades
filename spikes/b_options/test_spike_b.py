"""Regression guard for the Spike B findings: rerun on every engine version bump.

Two kinds of test:
- behaviour we rely on (physical delivery, cash settlement, slice invariance), and
- engine gaps our own code must cover (naked calls in cash accounts, unaffordable exercise,
  margin-account cash). If one of the gap tests starts failing, upstream changed and the
  matching workaround in docs/adr/0005 may be removable.
"""

import pytest
from spike_b import SCENARIOS, run_scenario

BY_NAME = {sc.name: sc for sc in SCENARIOS}

# Scenarios whose hand-worked broker expectation the engine meets as-is.
MATCHING = [
    "long call ITM -> exercised",
    "long call OTM -> expires worthless",
    "covered call ITM (cash acct) -> called away",
    "covered call ITM (margin acct) -> called away",
    "cash-secured put ITM (cash acct) -> assigned",
    "long put ITM, no shares (cash acct)",
    "same, with expiry desk at 15:58",
    "long put ITM, no shares, with expiry desk",
    "dividend module: $1.50 ex-div at 12:00 on 100 shares",
    "sliced 1s across expiry (= long call ITM)",
    "SPX index call ITM -> cash settled",
    "early exercise via InstrumentClose at 11:00",
]


def outcome(name: str):
    return run_scenario(BY_NAME[name])


@pytest.mark.parametrize("name", MATCHING)
def test_matches_hand_worked_expectation(name: str) -> None:
    sc = BY_NAME[name]
    out = run_scenario(sc)
    assert out.error is None
    assert out.positions == sc.expect_positions
    assert list(out.cash.values()) == [sc.expect_cash]


def test_itm_equity_option_delivers_shares_at_strike() -> None:
    fills = outcome("long call ITM -> exercised").fills
    assert fills[-2][1:] == (
        "SPY231117C00450000.SIM",
        "SELL",
        "1",
        "0.00",
        "EXPIRATION_SIM_PHYSICAL_CLOSE",
    )
    assert fills[-1][1:] == ("SPY.SIM", "BUY", "100", "450.00", "EXPIRATION_SIM_PHYSICAL_OPEN")


def test_index_option_settles_cash_at_intrinsic() -> None:
    fills = outcome("SPX index call ITM -> cash settled").fills
    assert fills[-1][1:] == ("SPX231117C04500000.SIM", "SELL", "1", "23.40", "EXPIRATION_SIM_CASH")


def test_settlement_is_slice_invariant() -> None:
    assert (
        outcome("long call ITM -> exercised").digest
        == outcome("sliced 1s across expiry (= long call ITM)").digest
    )


# ---- engine gaps our code must cover ------------------------------------------------


def test_gap_cash_account_allows_naked_short_call() -> None:
    out = outcome("naked short call (cash acct)")
    assert out.problems == []
    assert out.fills[0][1:3] == ("SPY231117C00450000.SIM", "SELL")


def test_gap_unaffordable_exercise_raises_from_run() -> None:
    out = outcome("long call ITM, not enough cash to exercise")
    assert out.error is not None and "would become negative" in out.error


def test_gap_margin_account_does_not_debit_delivered_stock() -> None:
    out = outcome("short put ITM (margin acct) -> assigned")
    assert out.positions == {"U": ("LONG", 100, "440.00")}
    assert out.cash == {"SIM": "100198.00"}  # broker cash would be 56198.00


def test_gap_settlement_needs_underlying_trades() -> None:
    out = outcome("quotes only, no underlying trades")
    assert out.positions == {"C450": ("LONG", 1, "2.03")}  # never settled


def test_gap_split_venues_debit_the_option_account() -> None:
    out = outcome("split venues (OPRA options, XNAS stock)")
    assert out.cash == {"OPRA": "54797.00", "XNAS": "100000.00"}
    assert out.positions == {"U": ("LONG", 100, "450.00")}  # shares sit on XNAS


def test_instrument_close_exercises_all_and_blocks_retrading() -> None:
    out = outcome("early exercise via InstrumentClose at 11:00")
    assert any("has expired" in p for p in out.problems)
