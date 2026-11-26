# ADR 0005: Option lifecycle uses built-in settlement plus our own broker layer

- **Status:** Accepted (synthetic data; re-check with real OPRA definitions)
- **Date:** 2026-11-26
- **Evidence:** [Spike B](../../spikes/b_options/README.md)

## Context

The plan assumed two fork patches for US equity options: marking contracts American and
physically settled, and delivering 100 shares per contract at exercise. Spike B read the
2.0.0rc9 settlement source and ran 18 expiry scenarios.

## Decision

1. **Expiry settlement is the engine's.** It already delivers shares at the strike for
   equity underlyings and settles index options in cash at intrinsic value. Both fork
   patches are **dropped**. Exercise style lives in our own instrument metadata; the engine
   only needs it for early exercise, which it doesn't support (below).
2. **One simulated venue per account.** All instruments (stock and options) are remapped
   at ingest to a single venue (`SIM`). Otherwise the option venue's account pays for
   delivered shares that land in a different account.
3. **Underlying trade prints are required.** Settlement reads the last trade. On every expiry
   day the data loader adds the official close (EQUS.SUMMARY) as a trade print at the
   expiry timestamp, so exercise is decided on the official close.
4. **An expiry desk in the replay controller.** It runs at expiry minus `desk_lead`
   (default 2 minutes for one-minute option data). It sells to close ITM long options the
   account can't settle: calls the cash can't pay for, and puts that would create short stock
   in a cash account. Without it the engine raises out of `run()` mid-settlement and leaves
   inconsistent state. The desk's actions are ledger entries the user can see.
5. **Cash-only corporate actions (dividends) are `SimulationModule`s.**
6. **Pre-trade rules are ours.** The engine's cash account accepts naked short calls. Order
   checks by account type and options approval level live in `ManualTrader` (designed in
   Spike C).
7. **Cost basis.** Exercise is recorded the engine's way (the option closes at 0, stock
   opens at the strike). Our position view shows the broker-style adjusted basis.

## Early exercise and assignment: candidate engine change

No extension point can move shares except at expiry. Injecting `InstrumentClose` works only
all-or-nothing, and it then closes the series to further trading. That is acceptable for
demos, not for v1.

- **Proposal:** a small engine API, roughly
  `exercise_option(position_id, quantity)`, that reuses the existing physical-settlement plan
  for a partial quantity. Exposed through `BacktestEngine` to Python, and used by both user
  exercise and our early-assignment module.
- **Upstream first:** propose it to Nautech as an issue or PR, since it is generic
  (American-style options in backtests). Fork only if it isn't accepted in time for Phase 2.
- Needed in **Phase 2**, not before. ADR 0002's rule holds: no fork until then.

## Consequences

- No fork is needed for Phase 1, and possibly not for Phase 2 if upstream accepts the
  exercise API.
- The data loader gains two jobs: remapping venues, and adding official-close prints on
  expiry days.
- The controller gains the expiry desk. Golden scenarios cover it (a desk sale, an
  unaffordable exercise).
- **Stock splits stay open.** They change position quantities, which no extension point
  supports. For v1, refuse replay windows that span a split in a symbol the account trades;
  revisit in Phase 2.
- Margin accounts need Spike C. The engine's margin account doesn't debit cash for stock and
  gives equities zero margin by default.
