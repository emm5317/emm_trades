# ADR 0003: Interactive replay by slicing `BacktestEngine.run`

- **Status:** Accepted (synthetic data; re-measure throughput on real data)
- **Date:** 2026-11-26
- **Evidence:** [Spike A](../../spikes/a_replay/README.md)

## Context

The headline feature is replaying a date range with play, pause, speed (1x–1000x) and jump,
while the user places orders mid-replay. The main risk was that the engine could only run a
backtest start-to-finish.

## Decision

A replay session is driven by a **replay controller** that owns one `BacktestEngine`:

1. **Stepping.** Each wake of a wall-clock tick (50 ms) calls
   `engine.run(start=sim_t, end=target - 1, streaming=True)`, where
   `target = sim_t + elapsed_wall × speed`. Pause means no calls. `engine.end()` runs once when
   the session finishes.
2. **Commands.** UI commands arrive in a queue. Between slices the controller stamps each one with
   the current simulated time, appends it to the command log, and submits it through
   `ManualTrader` (a `Strategy` subclass).
3. **Fill convention.** An order submitted between slices is processed on the **next data
   point** and fills against that quote. Golden scenarios encode this.
4. **Determinism.** Results do not depend on slice size, provided the controller cuts a
   slice exactly at each command's timestamp. A session is rebuilt by replaying its command log
   with slices cut at those timestamps. Backward "jump to time" is a rebuild up to that
   time; forward jump is an unpaced `run` to the target.
5. **Data loading.** Load the day in chunks (`clear_data()` + `add_data()` between
   streaming runs) from the Parquet catalog.
6. **UI streaming.** Do not attach a Python callback to every quote. After each slice, read
   `engine.cache.quote(id)` for the symbols on screen and push snapshots at about 20 Hz.
   Order and fill events are rare and go through `ManualTrader`'s event handlers.

## Consequences

- No fork patch is needed for replay; the "replay hooks" patch is dropped.
- Measured on synthetic data: ~800k quotes/s with 100 ms slices, so 1000x is far from the
  limit for the planned universe. Re-check on real EQUS.MINI and OPRA days.
- With minute-level option quotes (cbbo-1m), "next quote" can be up to 60 s of simulated
  time later. The UI must show the quote's as-of time, and a market order may fill at a
  different price than displayed. Tick-level cmbp-1 removes this.
