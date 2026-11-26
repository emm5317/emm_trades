# Spike B: options at expiry

**Status:** done on synthetic data (2026-11-26), NautilusTrader `2.0.0rc9`. Decision recorded in
[ADR 0005](../../docs/adr/0005-option-lifecycle.md). Source references are to the upstream
`v2.0.0rc9` tag, mainly `crates/execution/src/matching_engine/settlement.rs`.

```bash
uv run python spikes/b_options/spike_b.py   # 18 scenarios, < 1s
uv run pytest spikes/b_options              # regression guard
```

The setup is SPY at 450.00 on expiry day (Fri 2023-11-17), with a 450 call and a 440 put
quoting 1.98 / 2.03. From 15:00 the underlying drifts to its closing price and time value
decays to zero. Orders go in at 10:00. Zero fees, $100,000 start unless noted. Every expected
number in `spike_b.py` was worked out by hand first.

## Headline

**The planned "physical delivery" and "US option metadata" fork patches are not needed.**
The engine already settles equity options by delivering shares at the strike, and index
options in cash at intrinsic value. What remains is broker behaviour around the engine
(pre-expiry checks, account rules) and **partial early exercise or assignment**, which no
extension point can express.

## Answers

| # | Question | Answer |
|---|----------|--------|
| 1 | What does expiry settlement do? | At the expiry timestamp, **after** that timestamp's data, an expiry timer settles every open position. **ITM** means `spot > strike` for calls and `strike > spot` for puts, which at penny prices is OCC's ≥ $0.01 rule. **Equity underlying:** the option closes at 0.00 and `qty × 100` shares open at the strike, tagged `EXPIRATION_<venue>_PHYSICAL_CLOSE/OPEN`. **Index underlying:** closes at intrinsic (`EXPIRATION_<venue>_CASH`). **OTM:** closes at 0.00 (`..._OTM`). |
| 2 | Do the four core cases come out right? | **Yes.** Long call ITM: +100 shares at 450, cash 54,797.00. Long call OTM: 99,797.00. Covered call ITM: shares called away, 100,197.00. Cash-secured put ITM: +100 shares at 440, 56,198.00. All match the hand calculation to the cent. |
| 3 | What do the accounts allow? | **Cash account:** covered calls and cash-secured puts are allowed, but **so is a naked short call**. Naked short *stock* is rejected; naked short *options* are not. **Margin account:** delivered stock is **not debited from cash**, and equities carry **zero margin** by default, so $45k of stock sat on a $9.8k balance with nothing locked. |
| 4 | What does settlement need from the data? | **(a) Underlying trade prints.** The spot comes from `cache.price(underlying, LAST)`, which reads only trade ticks. With quote-only data the option **never settles**. **(b) One venue.** If the options sit on another simulated venue (OPRA vs XNAS), the **option venue's account pays the strike** while the shares land on the stock venue's account. |
| 5 | Deterministic when sliced? | **Yes.** Stepping in 1 s slices across the expiry gives the same digest as one slice. |
| 6 | Early exercise or assignment without a fork? | **Only all-or-nothing.** Injecting `InstrumentClose(CONTRACT_EXPIRED)` mid-life runs the same settlement path immediately: 2 ITM calls became 200 shares at 450. But it settles **every** contract of that series, and the series is then closed for the rest of the session ("Contract … has expired"). **Partial exercise or assignment needs an engine change.** `SimulationModule` returns only cash (`list[Money]`), so it cannot move shares. |

## What breaks, and the fix in our code

| Engine behaviour | Real broker | Our fix (no fork) | Verified |
|---|---|---|---|
| ITM long call the cash account can't afford: **`engine.run()` raises** `RuntimeError: Cash account balance would become negative`, after the option was already closed and the shares booked | Sells the option before the close, or doesn't exercise | **Expiry desk**: at 15:58 ET, sell to close ITM long calls the account can't pay for | ✅ sold at 2.34, cash 10,031.00, no crash |
| ITM long put with no shares in a cash account: **creates short stock** | Not allowed in a cash account | Expiry desk sells such puts too | ✅ sold at 2.62, cash 100,059.00 |
| Naked short call accepted in a cash account | Rejected | Pre-trade check in `ManualTrader` by account type and approval level | Spike C |
| Margin account: stock doesn't debit cash; equity margin 0 | Reg T debit balance; 50% / 25% | Set `margin_init/maint` on equities; our ledger computes broker cash | Spike C |
| Quote-only underlying never settles | — | Ingest the official close (EQUS.SUMMARY) as a trade print at 16:00:00 on expiry days | Rule recorded |
| Separate venues split the money from the shares | — | Put every instrument on **one** simulated venue (rewrite Databento venue suffixes at ingest) | Rule recorded |
| Exercise books the stock at the strike and realizes the premium as a loss on the option | Cost basis = strike + premium (calls) | Show an adjusted cost basis in our position view; keep the engine's records unchanged | Design note |

## Also verified

- **Dividends fit a Python `SimulationModule`.** A module returning `[Money(150, USD)]` once at the
  ex-time credited exactly $1.50 × 100 shares. `process()` returns `None` for "not ready" and a
  (possibly empty) list for a completed batch.
- **Fill timing rule** (also added to `spikes/a_replay/test_spike_a.py`). An order issued at T is
  processed with the **first event of the first timestamp strictly after T**, and matched against
  **its own instrument's book at that moment**. With one-minute option quotes, the underlying's
  quote usually comes first, so an option order fills at the quote the user was looking at. One
  consequence: the expiry desk must act by 15:58, because an order at 15:59 is only processed
  at 16:00, when the contract is already pending settlement and rejects it.

## Not covered

- **Stock splits.** A split changes position quantities. No extension point can do that
  (modules move cash only, and fills need a market price). Options: avoid replay windows that
  span a split in a held name (v1), or patch later. Decide in Phase 2.
- AM-settled index series, "do not exercise" instructions, pin risk.
- Real OPRA definitions: confirm the Databento loader's `OptionContract` fields
  (underlying symbol, multiplier, expiry timestamp) match what settlement expects.

## Raw output (abridged)

```
== long call ITM -> exercised [CASH] -> PASS
   fill t=  1860s SPY231117C00450000.SIM   BUY     1 @ 2.03
   fill t= 23400s SPY231117C00450000.SIM   SELL    1 @ 0.00     EXPIRATION_SIM_PHYSICAL_CLOSE
   fill t= 23400s SPY.SIM                  BUY   100 @ 450.00   EXPIRATION_SIM_PHYSICAL_OPEN
   cash: {'SIM': '54797.00'}  expected: 54797.00
== long call OTM -> expires worthless [CASH] -> PASS            cash 99797.00
== covered call ITM (cash acct) -> called away [CASH] -> PASS   cash 100197.00
== covered call ITM (margin acct) -> called away [MARGIN] -> PASS
== cash-secured put ITM (cash acct) -> assigned [CASH] -> PASS  +100 SPY @ 440, cash 56198.00
== short put ITM (margin acct) -> assigned [MARGIN] -> DIFF     cash 100198.00 (broker: 56198.00)
== naked short call (cash acct) [CASH] -> n/a                   accepted, no rejection
== long put ITM, no shares (cash acct) [CASH] -> PASS           SHORT 100 SPY @ 440
== long call ITM, not enough cash to exercise [CASH] -> DIFF
   ERROR engine.run raised: Cannot update cash account balance for fill ...:
         Cash account balance would become negative: -35203.00 USD
== long call ITM, not enough cash (margin acct) [MARGIN] -> n/a LONG 100 @ 450 on a 9797.00 balance, no margin
== same, with expiry desk at 15:58 [CASH] -> PASS               sold 2.34, cash 10031.00
== long put ITM, no shares, with expiry desk [CASH] -> PASS     sold 2.62, cash 100059.00
== dividend module: $1.50 ex-div at 12:00 on 100 shares -> PASS cash 55149.00
== quotes only, no underlying trades [CASH] -> n/a              option still LONG 1 after expiry
== split venues (OPRA options, XNAS stock) [CASH] -> n/a        OPRA 54797.00 / XNAS 100000.00
== sliced 1s across expiry (= long call ITM) [CASH] -> PASS     same digest as unsliced
== SPX index call ITM -> cash settled [CASH] -> PASS            SELL 1 @ 23.40, cash 102137.00
== early exercise via InstrumentClose at 11:00 [CASH] -> PASS   +200 SPY @ 450; re-buy REJECTED
12 scenarios matched hand-worked expectations
```
