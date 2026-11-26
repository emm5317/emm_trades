# Spike A: interactive replay

**Status:** done on synthetic data (2026-11-26), NautilusTrader `2.0.0rc9`, Python 3.13,
4-core cloud container. Decision recorded in [ADR 0003](../../docs/adr/0003-interactive-replay.md).

```bash
make spike-a                                          # full: 10 symbols, 6.5h, 1.17M quotes, ~45s
uv run python spikes/a_replay/spike_a.py --quick      # 1h, 72k quotes, ~8s
uv run pytest spikes                                  # regression guard for the findings
```

## Questions and answers

| # | Question | Answer |
|---|----------|--------|
| 1 | Can `BacktestEngine` be stepped in time slices, keeping state? | **Yes.** `engine.run(start, end, streaming=True)` over consecutive windows keeps clock, cache, orders and positions. `engine.end()` finalizes once at the end. |
| 2 | Can an order be injected between slices, and when does it fill? | **Yes.** `strategy.submit_order()` called while the engine is idle is queued and processed on the next data point. A market buy issued at +39.5s filled at the +40.0s quote's ask, not the stale +39s quote. |
| 3 | Is the result independent of slicing? | **Yes.** 40 scripted orders over 6.5h produced the same fills, balance and SHA-256 digest when run unsliced, or in 60s, 1s or 137ms slices (up to 170,860 slices). The controller must cut a slice at every command timestamp, which `run_sliced` does. |
| 4 | Throughput and slicing cost? | ~900k quotes/s unsliced; ~790k quotes/s in 100ms slices (~6 µs per slice). A Python `on_quote` callback on every quote roughly halves throughput (~400k quotes/s). |
| 5 | Does a paced controller hit 1x–1000x? | **Yes.** A 50 ms wall-clock tick that runs `[sim_t, target)` each wake hits 1x / 10x / 100x / 1000x exactly, with a worst step of ~8 ms at 1000x. Pause is simply not advancing. |
| 6 | Can data be fed in chunks? | **Yes.** `clear_data()` + `add_data(chunk)` between streaming runs (15-minute chunks) gives the same digest as loading the whole day at once. This is the path for catalog-backed days that don't fit comfortably in memory. |

## Raw output (full run)

```
generated 1,170,000 synthetic quotes in 2.9s (Python)

== E1/E2: slice stepping + order injection between slices ==
  quotes seen: 100 of 100 (state kept across slices)
  command at +39.5s -> filled at +40.0s
  BUY 10 @ 399.91; ask at that quote = 399.91

== E3: slice invariance (same commands, different slicing) ==
   unsliced:      81 slices, 35 fills, balance 247937.00 USD, digest 421549f5d5eff510, 1.22s
        60s:     449 slices, 35 fills, balance 247937.00 USD, digest 421549f5d5eff510, 1.50s
         1s:   23461 slices, 35 fills, balance 247937.00 USD, digest 421549f5d5eff510, 1.29s
      137ms:  170860 slices, 35 fills, balance 247937.00 USD, digest 421549f5d5eff510, 1.62s
  identical across slicings: True

== E6: chunked data feed (clear_data + add_data between streaming runs) ==
  in-memory digest 421549f5d5eff510, chunked digest 421549f5d5eff510, identical: True

== E4: throughput and slicing overhead ==
  dataset: 1,170,000 quotes over 6.5h sim = 50 quotes/s of sim time
  python on_quote=no   slice= unsliced:   1.30s wall,    903,189 quotes/s,  18,064x real time
  python on_quote=no   slice=       1s:   1.43s wall,    818,714 quotes/s,  16,374x real time,  61.1 us/slice
  python on_quote=no   slice=    100ms:   1.48s wall,    788,776 quotes/s,  15,776x real time,   6.3 us/slice
  python on_quote=yes  slice= unsliced:   2.44s wall,    478,901 quotes/s,   9,578x real time
  python on_quote=yes  slice=       1s:   2.91s wall,    401,874 quotes/s,   8,037x real time, 124.4 us/slice
  python on_quote=yes  slice=    100ms:   2.93s wall,    399,156 quotes/s,   7,983x real time,  12.5 us/slice

== E5: wall-clock paced controller (play / speed / pause) ==
      1x: sim advanced      1.0s in 1.0s wall ->     1.0x achieved, worst step   0.3 ms
     10x: sim advanced      9.5s in 1.0s wall ->    10.0x achieved, worst step   0.2 ms
    100x: sim advanced     95.0s in 1.0s wall ->   100.0x achieved, worst step   3.1 ms
   1000x: sim advanced    950.2s in 1.0s wall ->  1000.0x achieved, worst step   7.9 ms
  paused: sim advanced      0.0s in 0.5s wall ->     0.0x achieved, worst step   0.0 ms
   1000x: sim advanced    950.2s in 1.0s wall ->  1000.0x achieved, worst step   6.5 ms
```

## Side observations

- **2.x requires an explicit fee model** on every backtest venue (`FixedFeeModel(Money(0, USD))`
  for zero fees); omitting it raises.
- **Cash accounts come with basic protections built in.** A naked short sale was `REJECTED` and a buy
  for 40x the account's cash was `DENIED` by the risk engine. No custom code needed.
- **The cache holds the latest quote without any subscription.** The UI stream can read
  `engine.cache.quote(id)` after each slice instead of paying for a Python callback per quote.
- `LoggerConfig(stdout_level=...)` takes a `LogLevel` enum, not a string.

## Caveats (what this spike did *not* prove)

- **Synthetic density.** 50 quotes/s across 10 symbols is far lighter than real data. A real
  SPY day on EQUS.MINI mbp-1 and a filtered OPRA chain at cmbp-1 may be 10–100x denser. At
  the measured ~800k quotes/s that still leaves headroom (a 20M-event day ≈ 25s ≈ 900x
  real time), but it must be re-measured on real Databento data.
- **Data loading not measured.** Building `QuoteTick` objects in Python cost ~2.5 µs each; the
  real path is the Parquet catalog, measured once data exists.
- **Equities only.** Options instruments, expiry and margin are Spikes B and C.
- **Single process, no API.** The worker/API split is week 2's thin slice.
