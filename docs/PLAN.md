# Trading Simulator — Build Plan

*Living document. Original draft 2026-11-25; revised 2026-11-26 after the first planning session
and Spike A. Decisions are recorded in [`docs/adr/`](adr/).*

## Summary

A personal US stocks-and-options trading simulator: open an account with a bankroll, trade by
hand against replayed or live market data, and see realistic fills, margin, expirations and
P&L. The engine is **NautilusTrader 2.x**, used as a pinned dependency for now; market data
comes from **Databento**; the UI is a **Next.js** web app. Replay of historical data comes
first because it is cheap, deterministic and testable; live paper trading follows.

### What changed in this revision

| Topic | Original draft | Now | Why |
|-------|----------------|-----|-----|
| Engine version | "2.x" | `nautilus_trader==2.0.0rc9`, pinned exactly; bumps gated on the full test suite | [ADR 0001](adr/0001-engine-nautilustrader-2x-pinned.md) |
| Fork | Fork in week 1, CI-built wheels | Use the PyPI wheel; fork only when a spike confirms a core patch | [ADR 0002](adr/0002-defer-fork-until-a-patch-is-needed.md) |
| Interactive replay | Risk #1, Spike A | **Answered:** sliced `run(streaming=True)` works, results don't depend on slice size, ~800k quotes/s | [ADR 0003](adr/0003-interactive-replay.md) |
| Replay-hooks fork patch | "Likely" | **Dropped**: not needed | Spike A |
| Redis | Phase 1 | Proposed: defer to Phase 4 | [ADR 0004](adr/0004-defer-redis-until-live-paper.md) (proposed) |
| App repo | `tradesim/` | `emm_trades` (this repo) | — |
| Spike data | Databento from day 1 | Synthetic data until the Databento account exists | No account yet |

### Key decisions

| Decision | Choice | Why |
|----------|--------|-----|
| Engine | NautilusTrader `2.0.0rc9` (Rust core, PyO3 Python API) | Matching engine, fill/fee models, cash and margin accounts, option settlement and Greeks already exist |
| Fork model | None yet; thin fork on a release tag once a patch is confirmed | Every need so far fits extension points |
| Where our code lives | Separate packages (`sim/`, `api/`, `web/`) that depend on Nautilus | Easy upgrades; keeps our code out of the LGPL tree. This repo is MIT |
| License posture | LGPL-3.0 for Nautilus; fine for personal use | If ever distributed, changes to Nautilus files stay LGPL with source. Some crates list AGPL-3.0-only: audit before any commercial release |
| Market data | Databento: OPRA plus a US equities dataset; historical pay-as-you-go first | One API for history and live; native Nautilus adapter |
| Asset scope | US equities, ETFs, equity/ETF/index options | Futures, futures options and crypto later |
| Build order | Replay → options → margin and spreads → live paper | Each phase is usable on its own and de-risks the next |

## Product scope

"Full functionality" means a simulator a real trader would trust: fills against the bid/ask,
real option lifecycles, and margin that blocks trades a broker would block.

| Feature | Tier | Notes |
|---------|------|-------|
| Accounts with a starting bankroll, reset, multiple named accounts | MVP | Cash account only at first |
| Replay a date range: play, pause, speed (1x–1000x), jump to time | MVP | Proven feasible in Spike A |
| Stock and ETF orders: market, limit, stop, stop-limit; DAY and GTC | MVP | Bracket and OCO in v1 |
| Positions, cash, realized and unrealized P&L, fills blotter | MVP | From the engine's event stream |
| Price chart with your fills marked | MVP | Candles built from replayed data |
| Option chain with bid/ask, IV and Greeks | v1 | Nautilus exposes `black_scholes_greeks`, `imply_vol`, `imply_vol_and_greeks`; our fallback for stale quotes |
| Single-leg options: buy/sell to open and close | v1 | 100x multiplier, per-contract fees (`PerContractFeeModel` exists) |
| Expiration: auto-exercise ITM, worthless OTM | v1 | Engine settles at expiry; US equity rules on top (Spike B) |
| Early assignment of short options | v1 | `SimulationModule`; mainly short calls before ex-dividend |
| Multi-leg orders: verticals, straddles, strangles, iron condors | v1 | Net debit/credit; `OptionSpread` instrument exists |
| Margin account: buying power, approval levels, Reg T-style rules | v1 | Covered calls, CSPs, defined-risk spreads first (Spike C) |
| Dividends and stock splits | v1 | Dated corporate-action events |
| Performance analytics: equity curve, drawdown, Sharpe, win rate | v1 | Per account and per session |
| Live paper trading against a live feed | v1 | Nautilus sandbox adapter + Databento live |
| Short stock with borrow fees | Later | Needs a borrow-rate source |
| Payoff diagrams and what-if risk | Later | Same pricing code |
| Strategy scripting | Later (open question: earlier?) | `ManualTrader` is already a `Strategy` |
| Futures, futures options, crypto | Later | Instrument model supports them |
| Portfolio margin | Later | Only if useful |

## System architecture

```
 Browser (Next.js)
   │  REST: commands          WebSocket: per-session snapshots + events
   ▼
 API (FastAPI)  ──── Postgres (accounts, sessions, command log, ledger mirror)
   │  local channel (pipes/socket) in Phases 1–3; Redis in Phase 4 (ADR 0004)
   ▼
 Session worker (one process per active session)
   ├─ ReplayController  — wall-clock pacing, slices, command stamping   [ours]
   ├─ ManualTrader      — Strategy that submits UI commands as orders    [ours]
   ├─ Fee / fill models, SimulationModules (options lifecycle, divs)    [ours]
   └─ BacktestEngine (replay)  |  sandbox exec + Databento live (Phase 4) [Nautilus]
          ▲
          └── Parquet data catalog (local SSD) ◄── Databento downloads (cost-capped)
```

Replay reads only from the local catalog; only downloads and the Phase 4 live feed reach
Databento.

## Nautilus extension points

| Need | Mechanism | Status |
|------|-----------|--------|
| Accept orders from the UI | `ManualTrader(Strategy)`; controller calls `submit_order` between slices | **Proven** (Spike A) |
| Interactive replay | `BacktestEngine.run(start, end, streaming=True)` per slice; `end()` once | **Proven** (Spike A) |
| Large days | `clear_data()` + `add_data(chunk)` between streaming runs | **Proven** (Spike A) |
| Live paper trading | Sandbox execution client + Databento live data client | Both adapters ship in 2.0.0rc9; Phase 4 |
| Realistic fills | Fill models (`DefaultFillModel`, `OneTickSlippageFillModel`, `SizeAwareFillModel`, …) or Python `FillModel` subclass | Available |
| Commissions and fees | `FeeModel` subclass; `PerContractFeeModel`, `CappedOptionFeeModel` exist. **2.x requires an explicit fee model per venue** | Available |
| Cash-account protections | Built in: naked shorts rejected, overspend denied | **Observed** (Spike A) |
| Option expiry | Built-in option settlement (present in the binary); exact behaviour for US equity options unverified | Spike B |
| Early assignment, dividends, splits | Python `SimulationModule` subclass (`process(ts_now, ctx)` sees instruments, books, positions) | Spike B |
| Margin | `MarginModel` subclass — **per instrument only**, no portfolio view | Spike C |

### Candidate core patches (each needs a spike and an ADR first)

- **US equity option metadata.** `OptionContract` in 2.0.0rc9 has no exercise-style or
  settlement-type field. Possible without a fork: carry it in the instrument's `info` dict
  and act on it in a `SimulationModule`.
- **Physical delivery.** Exercise and assignment deliver 100 shares per contract, not cash.
- **Strategy-based margin.** `MarginModel` can't see other positions. Possible without a
  fork: a pre-trade check in `ManualTrader` plus our own account rules. Possible with a
  fork: portfolio-aware margin.
- ~~Replay hooks~~: dropped, slicing is fine-grained enough (ADR 0003).

### Fork mechanics (when triggered)

1. Fork `nautechsystems/nautilus_trader`; branch `sim/main` from the pinned release tag.
2. Short series of focused commits, each with a test and an "upstreamable?" note.
3. Rebase on each upstream release we adopt; gate on the full suite.
4. CI builds wheels (Rust core + Python bindings); this repo pins that exact build.
5. Send generic fixes upstream (requires Nautech's CLA).

## Tech stack

| Layer | Choice | Notes |
|-------|--------|-------|
| Engine | NautilusTrader `2.0.0rc9` | Python 3.12–3.14 supported; we use 3.13 |
| Simulation service | Python 3.13, one worker process per active session | `sim/` package (`emm_sim`) |
| API | FastAPI, Pydantic v2, WebSockets | `api/` package (`emm_api`) |
| Worker messaging | Local channel now; Redis in Phase 4 | ADR 0004 (proposed) |
| Relational store | Postgres 17, SQLAlchemy 2, Alembic | Users, accounts, sessions, command log, ledger mirror |
| Market data store | Nautilus Parquet catalog on local SSD; DuckDB for ad-hoc queries | Download once, replay forever |
| Frontend | Next.js (App Router), React, TypeScript | TanStack Query (server state), Zustand (streaming state) |
| UI components | Tailwind, shadcn/ui, AG Grid | Option chain and blotter |
| Charts | TradingView Lightweight Charts | Candles, volume, fill markers |
| API contract | OpenAPI → `openapi-typescript` | One source of truth |
| Tooling | uv (workspace), pnpm, ruff, pyright, pytest + hypothesis, Playwright | `make lint test` |
| CI and deploy | GitHub Actions; Docker Compose; one VPS or home server | Auth only if others use it |

## Market data plan

Phases 1–3 use historical data only: pay-as-you-go Databento downloads into the local catalog.
A live subscription waits for Phase 4. **Until the account exists, spikes use synthetic data**,
and the download tooling is written so it runs as soon as an API key is added.

| Dataset | Schemas | Used for |
|---------|---------|----------|
| EQUS.MINI | mbp-1, trades; ohlcv-1m | Stock fills against the bid/ask; charts |
| OPRA.PILLAR | definition, cbbo-1m, cmbp-1, statistics, trades | Contract list, chain, NBBO for fills, open interest |
| EQUS.SUMMARY | ohlcv-1d | Official closes for EOD marks and expiry checks |
| Corporate actions | dividends, splits | Dividend credits, split adjustments, early-assignment checks |

**Fidelity tiers.** cbbo-1m (minute NBBO) is cheap and fine for the first options release, but
an order can wait up to 60 s of simulated time for its fill quote (ADR 0003). cmbp-1 (tick
NBBO, from 2023-03-28) is the upgrade for short-dated trading.

**Cost controls.** Run Databento's cost estimate before every download and refuse jobs above a
configured cap. Start with ~10 liquid underlyings and a few days. Filter options to expiries
≤ 60 days and strikes within ±20% of spot. Batch downloads for cmbp-1. Confirm current OPRA
live pricing before Phase 4.

**Licensing.** Personal, non-professional use is the simple case. Showing data to other users is
redistribution and needs an agreement. Decide before a second user.

## Domain model

Nautilus is the source of truth for orders, fills, positions and balances. Postgres keeps an
append-only mirror for history, analytics and restore. Replay is deterministic and
slice-invariant (Spike A), so a session is rebuilt by re-running the engine with the same
commands at the same simulated timestamps.

- **Account:** name, type (cash/margin), starting bankroll, options approval level (0–4), fee schedule.
- **Session:** one run of an account: mode (replay/live paper), universe, replay window, speed, status.
- **Command:** every user action (place/modify/cancel/exercise) with its simulated timestamp.
  The controller cuts a slice at each command's timestamp, which makes rebuilds exact.
- **Reset:** starts a new session with a fresh engine; earlier sessions stay for comparison.

**Ledger.** Append-only entries: fill, fee, dividend, exercise, assignment, expiry, split,
deposit. Each carries simulated and wall-clock times, instrument, qty, price, cash change and
engine IDs. Money is never a float: Nautilus fixed-point types in the engine, `NUMERIC` in
Postgres, strings in scenario files. **Invariant on every step:** cash = starting bankroll + Σ
ledger cash changes = engine account balance.

### Options lifecycle

| Event | Rule | Where it lives |
|-------|------|----------------|
| Expiry, ITM by ≥ $0.01 | Auto-exercise; long side receives/delivers 100 shares per contract at strike | Engine settlement + physical delivery (Spike B decides module vs patch) |
| Expiry, OTM | Expires worthless; removed from positions | Engine settlement |
| Holder early exercise | User command; delivers shares at strike | `ManualTrader` command + `SimulationModule` |
| Early assignment, short call | Assign when remaining time value < next dividend, day before ex-date | `SimulationModule`; configurable |
| Deep ITM short put | Optional assignment when time value ≈ 0 | `SimulationModule`; off by default |
| Cash-settled index options (SPX, NDX) | European; cash at official settlement value | Engine settlement; AM-settled series need their own price |
| "Do not exercise" | Opt out before cutoff | Later (pin risk) |

### Account rules (v1, simplified)

| Rule | Cash account | Margin account |
|------|--------------|----------------|
| Buy stock | Paid in full | 50% initial; 25% maintenance |
| Buy options | Paid in full | Paid in full |
| Covered call | 100 shares per contract | Same |
| Cash-secured put | Strike × 100 in cash | Same, or margin requirement |
| Defined-risk spread | Not allowed | Requirement = max loss |
| Naked short option | Not allowed | 20% of underlying − OTM amount + premium (10% floor) |
| Margin call | n/a | Below maintenance: block new risk, then liquidate (engine liquidation settings) |

T+1 settlement and the pattern day trader rule start as off-by-default toggles.

## Phased roadmap

No phase starts until the previous phase's gate passes. Durations are part-time estimates.

| Phase | Scope | Gate (golden scenarios) | Estimate |
|-------|-------|-------------------------|----------|
| **0. Foundation** | Spikes A–C, skeleton, first golden scenario, data tooling | Spike ADRs written; `equity-001` passes | 2 weeks |
| **1. Replay MVP (stocks)** | Accounts, replay controls, stock orders (mkt/lmt/stp/stp-lmt, DAY/GTC), positions, P&L, blotter, chart with fills; Postgres mirror; command-log rebuild | ~10 equity scenarios; property tests on ledger invariants; determinism hash | 4–6 weeks |
| **2. Options** | Chain with IV/Greeks, single-leg options, expiry (exercise/worthless, physical delivery), early exercise, early assignment, dividends and splits | ~10 option-lifecycle scenarios (assignment, delivery, split-adjusted deliverable) | 4–6 weeks |
| **3. Margin and spreads** | Margin account, approval levels, Reg T-style requirements, multi-leg combo orders, margin calls, analytics | ~10 margin/spread scenarios (vertical expiring with one leg ITM, margin call liquidation) | 3–5 weeks |
| **4. Live paper** | Sandbox execution against Databento live; Redis; session persistence | Same scenarios still pass; cross-check vs Alpaca paper | 2–3 weeks |

Live paper trading lands roughly 4–5 months in.

## Testing and validation

- **Golden scenarios** (`scenarios/*.yaml`): data slice + timed commands + hand-worked expected
  ledger, positions and cash. Grow to ~30. They gate every phase and every engine bump.
  The format is drafted in [`scenarios/README.md`](../scenarios/README.md); the first one is
  [`equity-001-round-trip.yaml`](../scenarios/equity-001-round-trip.yaml).
- **Property tests (hypothesis):** cash reconciles with the ledger; a cash account never goes
  negative; position = Σ fills; equity = starting cash + realized + unrealized.
- **Determinism:** the same session twice → identical ledger hash; and **slice invariance**
  (Spike A's `test_result_is_independent_of_slicing`).
- **Engine regression:** `spikes/*/test_*.py` re-verify spike findings on every version bump.
- **Cross-check:** same simple trades on Alpaca paper; expect the same direction, not identical prices.
- **End-to-end:** Playwright places an order and sees the fill and P&L update.
- **Performance:** baseline from Spike A on synthetic data is ~800k quotes/s with 100 ms slices.
  Set the CI target once real Databento data is measured.

## Repo layout

```
emm_trades/                 # app monorepo (this repo, MIT)
  sim/src/emm_sim/          # session workers and engine glue
    replay/                 #   replay controller, slicing, pacing
    modules/                #   SimulationModules: options lifecycle, dividends
    models/                 #   fee and fill models
    data/                   #   Databento download, cost checks, catalog tools
  api/src/emm_api/          # FastAPI app
  web/                      # Next.js app (week 2)
  scenarios/                # golden scenario YAML
  spikes/                   # time-boxed experiments + regression tests
  docs/PLAN.md, docs/adr/   # this plan; one ADR per settled question
  infra/                    # docker-compose, CI workflows
```

A uv workspace manages Python (`sim`, `api`); pnpm will manage `web/`. `make lint test` must stay
green. Work trunk-based with short-lived branches and PRs.

## Risks

| Risk | Impact | Mitigation | Status |
|------|--------|------------|--------|
| Replay stepping too coarse | Laggy UI, late orders | Spike A | **Retired**: slices down to 100 ms cost ~6 µs each |
| US equity option gaps (American exercise, physical delivery) | Wrong P&L at expiry | Spike B; module or fork patch | Open; `OptionContract` lacks the fields |
| Strategy-based margin not expressible | Can't block trades a broker blocks | Spike C; pre-trade check or patch | Open; `MarginModel` is per instrument |
| Upstream churn while 2.0 is an RC | Painful bumps | Exact pin; bump gate; spike regression tests | Mitigated |
| Real data density much higher than synthetic | Slower replay | Re-measure on Databento data; chain filtering | Open |
| Minute-level option quotes delay fills | Fill price ≠ displayed price | Show as-of time; cmbp-1 upgrade | Accepted for v1 |
| Options data volume and cost | Surprise bills | Cost cap per job; filtering; minute before tick | Planned |
| Wide/stale quotes on illiquid strikes | Unrealistic fills | Fill only at NBBO; warn on wide markets; block market orders over a spread threshold | Planned |
| License terms if ever sold | Distribution limits | Separate packages; audit before release | Watch |
| Data redistribution | Can't add users | Settle before a second user | Watch |

## Open questions

1. Personal tool or possible product? Drives the license and data decisions. *(Assumed personal for now.)*
2. How far back should replay go, and is minute-level option data acceptable at first?
3. Should strategy scripting move earlier? `ManualTrader` is already a `Strategy`, so it is cheap.
4. Confirm ADR 0004 (defer Redis to Phase 4).

## First two weeks

### Week 1: foundation and spikes

- [x] Monorepo skeleton: uv workspace (`sim`, `api`), ruff, pytest, Makefile, Postgres compose
- [x] Pin `nautilus_trader==2.0.0rc9` (fork deferred, ADR 0002)
- [x] **Spike A, interactive replay**: done on synthetic data (ADR 0003)
- [ ] Open a Databento account; add the key as an environment credential (never committed)
- [ ] `emm_sim.data`: cost-checked download of one day of SPY (EQUS.MINI mbp-1) and filtered SPY
      options (OPRA.PILLAR definition + cbbo-1m) into a Parquet catalog
- [ ] Re-run Spike A throughput on the real SPY day
- [ ] **Spike B, options at expiry**: long call, short put and covered call through expiry
      (synthetic chain first); check exercise style, settlement, share delivery; decide module vs patch

### Week 2: decisions and thin slice

- [ ] **Spike C, margin**: Reg T requirements as pre-trade check vs `MarginModel` vs fork patch
- [ ] ADRs for Spikes B and C; lock the fork patch list (possibly empty)
- [ ] Golden scenario runner; `equity-001-round-trip` passes
- [ ] Promote `ReplayController` and `ManualTrader` from the spike into `emm_sim`
- [ ] Thin slice: FastAPI + one session worker + a Next.js page streaming replayed SPY quotes over a WebSocket
- [ ] CI: GitHub Actions running `make lint test`
