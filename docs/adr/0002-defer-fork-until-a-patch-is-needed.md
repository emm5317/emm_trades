# ADR 0002: Defer the NautilusTrader fork until a core patch is confirmed

- **Status:** Accepted
- **Date:** 2026-11-26

## Context

The original plan forks NautilusTrader in week 1, keeps a `sim/main` branch on a release tag,
and builds our own wheels in CI. A fork has ongoing costs: rebases, a Rust build in CI, and a
wheel to host. So far, every confirmed need fits the published extension points: Python
`Strategy` subclasses, `FeeModel`, `FillModel`, `MarginModel`, `SimulationModule`, and sliced
`BacktestEngine.run`.

## Decision

- Depend on the **published PyPI wheel** (ADR 0001) until a spike confirms a change that
  can only be made in Nautilus core.
- When that happens, create the fork as planned (separate repo, `sim/main` on the pinned tag,
  CI-built wheels, a small rebased patch set), and switch `sim/pyproject.toml` to that wheel.
- Each candidate patch gets its own ADR saying why an extension point is not enough.

## Candidate patches to watch (from Spikes B and C)

- ~~US option metadata, physical delivery~~: **not needed**. The engine already delivers
  shares at expiry (ADR 0005).
- **Partial early exercise / assignment** (Phase 2): no extension point can move shares
  outside expiry. Propose upstream first (ADR 0005).
- `MarginModel` is called **per instrument** (instrument, qty, price, leverage) with no view of
  the portfolio, so it cannot express spread, covered-call or cash-secured-put requirements.
  Spike C decides between a pre-trade check in our own code and a fork patch.

*Updated 2026-11-26 after Spike B.*

## Consequences

- Week 1 needs no Rust toolchain or wheel pipeline.
- Our code still lives in separate packages (`sim/`, `api/`), so the LGPL tree stays untouched
  either way.
