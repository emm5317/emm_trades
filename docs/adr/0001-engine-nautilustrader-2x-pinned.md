# ADR 0001: Engine is NautilusTrader 2.x, pinned to an exact release

- **Status:** Accepted
- **Date:** 2026-11-26

## Context

We need a matching engine with fill and fee models, cash and margin accounts, and option
instruments. NautilusTrader provides these. On 2026-11-26 PyPI has `1.231.0` (stable) and
`2.0.0rc9` (pre-release). The 2.x line is Rust-native with a PyO3 Python API; 1.x is the older
Cython API. Code written against 1.x would need porting.

## Decision

- Build against **`nautilus_trader==2.0.0rc9`**, pinned exactly in `sim/pyproject.toml` and the
  `uv.lock` file.
- Because 2.x is still a release candidate, a version bump is a deliberate change: one PR
  that bumps the pin and passes the full test suite, including `spikes/` regression tests and
  every golden scenario.
- Upgrade to 2.0.0 final when it ships, using the same gate.

## Consequences

- No port from 1.x later.
- RC churn is real: expect API breaks between RCs. The gate catches them; the pin keeps
  them out of day-to-day work.
- The 2.x stubs (`.pyi`) are the most reliable API reference; online docs may describe 1.x.
