# Next session handoff

*Written 2026-11-26 at the end of session 1. Delete or rewrite this file once it has been
picked up.*

## Where things stand

Phase 0 (foundation), week 1 of the [build plan](PLAN.md).

| Item | Status | Where |
|------|--------|-------|
| Monorepo skeleton (uv workspace `sim` + `api`, ruff, pytest, Makefile, Postgres compose) | Done | repo root |
| Engine pinned: `nautilus_trader==2.0.0rc9`, no fork | Done | [ADR 0001](adr/0001-engine-nautilustrader-2x-pinned.md), [ADR 0002](adr/0002-defer-fork-until-a-patch-is-needed.md) |
| **Spike A** (interactive replay) | Done | [spikes/a_replay](../spikes/a_replay/README.md), [ADR 0003](adr/0003-interactive-replay.md) |
| **Spike B** (options at expiry) | Done | [spikes/b_options](../spikes/b_options/README.md), [ADR 0005](adr/0005-option-lifecycle.md) |
| **Spike C** (margin) | **Started: source reading only; no code yet** | this file, below |
| Redis deferred to Phase 4 | Proposed, awaiting the user | [ADR 0004](adr/0004-defer-redis-until-live-paper.md) |
| First golden scenario | Written, no runner yet | [scenarios/equity-001-round-trip.yaml](../scenarios/equity-001-round-trip.yaml) |

`make lint` and `make test` (25 tests) pass on branch `claude/quirky-meitner-5makl7`.

## Decisions taken with the user

- Session scope: plan docs, then skeleton, then spikes, in that order.
- Engine `2.0.0rc9`, pinned exactly; bumps gated on the full test suite.
- Fork only when a spike confirms a core patch. Current candidate list: **partial early
  exercise/assignment** (Phase 2, propose upstream first). Spike C may add strategy margin.
- Synthetic data until the user opens a Databento account. The key must come in through the
  secure credential form, never pasted into chat or committed.

## Open questions for the user

1. Confirm ADR 0004 (defer Redis to Phase 4).
2. Personal tool or possible product? Assumed personal.
3. How far back should replay go; is minute-level option data acceptable at first?
4. Move strategy scripting earlier?
5. Databento account status.

## Spike C: plan and what is already known

**Goal:** decide how Reg T-style margin is enforced (stock 50% initial / 25% maintenance;
long options paid in full; covered calls; cash-secured puts; defined-risk spreads =
max loss; naked short options = 20% of underlying − OTM amount + premium, 10% floor;
margin calls). The three options are: the engine's `MarginModel`, our own pre-trade layer,
or a fork patch.

### Known from Spikes A and B (verified)

- **Cash account:** rejects naked short *stock* orders and overspending. **Accepts naked short
  calls** and cash-secured puts, and doesn't reserve the put's strike × 100 collateral.
  Settlement fills can still create short stock (long put exercised with no shares).
- **Margin account:** stock bought (or delivered at assignment) **does not debit cash**.
  Balance = start + realized P&L. Equities carry **zero margin by default**, so leverage is
  unlimited unless `margin_init` / `margin_maint` are set on the instrument.
- An unaffordable exercise in a cash account makes `engine.run()` raise. The expiry desk
  (ADR 0005) prevents this.

### Known from source (upstream `v2.0.0rc9`; not yet run)

- `crates/model/src/accounts/margin_model.rs`:
  - `StandardMarginModel`: margin = notional × `margin_init` (or `margin_maint`); leverage ignored.
  - `LeveragedMarginModel` (**the default**): margin = notional / leverage × rate.
  - Both are **per instrument**: `(instrument, quantity, price, leverage)`, with no portfolio view.
    For an option, notional is computed from the **option's own price** (premium × multiplier),
    so "20% of the underlying" can't be expressed without extra state.
- A Python `MarginModel` subclass is possible (stub: `nautilus_trader.model.MarginModel`).
  It could hold a reference to the engine cache to see the underlying price and other
  positions. That's hacky; untested whether it's called, or how often requirements refresh
  when a *different* position changes (for example, selling the stock under a covered call).
- Files still to read: `accounts/margin.rs` (how locked margin and free balance are computed),
  `accounts/cash.rs` (`allow_cash_borrowing`, short-sale rejection), the risk engine's
  pre-trade balance checks (`crates/risk/`), and the venue's liquidation settings
  (`liquidation_enabled`, `liquidation_trigger_ratio`).

### Leading hypothesis to test first

**Margin account = engine CASH account with `allow_cash_borrowing=True`, plus our own Reg T
layer.** That gives broker-style cash: stock purchases debit cash, and a negative balance is
the margin loan. That's the semantics the ledger and UI want. Our layer then owns
requirements, buying power, pre-trade checks, margin calls and liquidation (via orders).
It also removes the Spike B crash for margin accounts (negative cash becomes a margin call,
not an exception). The alternative to compare: engine MARGIN account with per-instrument
rates (+ optionally a cache-aware Python `MarginModel`).

### Planned experiments (`spikes/c_margin/spike_c.py`, same style as Spike B)

1. Engine MARGIN account, Equity `margin_init=0.5, margin_maint=0.25`, both margin models:
   buy $90k of stock on $50k (should pass) and $110k (should be denied). Inspect
   `margins()`, locked vs free.
2. Short option margin in a MARGIN account with option `margin_init` set: show it scales
   with premium, not the underlying.
3. Python `MarginModel` subclass: is it called, with what price, and when?
4. CASH account with `allow_cash_borrowing=True`: stock beyond cash, short options, short
   stock orders, unaffordable exercise (no crash?).
5. Liquidation: `liquidation_enabled` behaviour when equity falls below maintenance.
6. Prototype the Reg T layer (pure Python, `Decimal`): requirements per position group
   (long stock, covered call, CSP, vertical, naked), a pre-trade check (projected initial
   requirement ≤ equity), buying power, and a maintenance check. Run it in front of the
   chosen engine account on ~10 hand-worked cases (allowed/blocked, margin call trigger).
7. Write `spikes/c_margin/README.md`, ADR 0006 (margin enforcement), regression tests;
   lock the fork patch list in ADR 0002; update PLAN.md.

## After Spike C (from PLAN.md, week 2)

1. Golden scenario runner; make `equity-001-round-trip` pass.
2. Promote `ReplayController` (slicing, pacing, command log, expiry desk) and `ManualTrader`
   (pre-trade checks) from the spikes into `emm_sim`, with tests.
3. Thin slice: FastAPI + one session worker + a Next.js page streaming SPY quotes over a WebSocket.
4. CI: GitHub Actions running `make lint test`.
5. When a Databento key exists: cost-checked download tooling; re-measure Spike A throughput on
   a real SPY day; check OPRA `OptionContract` fields against what settlement expects.

## Environment notes

- `make sync` installs everything (uv workspace; Python 3.13).
- The 2.x `.pyi` stubs under `.venv/lib/python3.13/site-packages/nautilus_trader/` are the most
  reliable API reference. Online docs may describe 1.x.
- Upstream source for reading: a public repo, so no access needs adding. Clone the pinned tag:

  ```bash
  GIT_LFS_SKIP_SMUDGE=1 git clone --depth 1 --branch v2.0.0rc9 https://github.com/nautechsystems/nautilus_trader ../nautechsystems/nautilus_trader
  ```

- 2.x gotchas: every backtest venue needs an explicit `fee_model`; `LoggerConfig` takes a
  `LogLevel` enum; orders fill per the timing rule in ADR 0003.
