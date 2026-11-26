# Golden scenarios

Hand-checked scenarios that gate every phase and every engine version bump. Each file holds a
small data slice, a list of timed commands, and the expected ledger, positions and cash, all
worked out by hand **before** the scenario is run.

Format (draft; the runner arrives in week 2):

```yaml
id: equity-001-round-trip
description: Buy 100 SPY at the ask, sell later at the bid, cash account, zero fees.
account: { type: cash, starting_cash: "100000.00", fees: zero }
instruments:
  - { id: SPY.XNAS, kind: equity, price_increment: "0.01" }
quotes:            # t = seconds after session open; bid/ask sizes default to 100
  - { t: 0,  id: SPY.XNAS, bid: "450.00", ask: "450.01" }
  - { t: 60, id: SPY.XNAS, bid: "451.00", ask: "451.01" }
commands:          # issued at simulated time t; fills land on the next quote
  - { t: 30, action: market, id: SPY.XNAS, side: buy,  qty: 100 }   # no quote until t=60
  - { t: 90, action: market, id: SPY.XNAS, side: sell, qty: 100 }
expect:
  ...
```

Fill timing (ADR 0003): an order issued at `t` is processed with the first event of the
first timestamp strictly after `t`, against its instrument's book at that moment. When
several instruments share a timestamp, list them in the order they should be processed.

Rules:
- Money values are strings, never floats.
- Every expected number has a one-line comment showing the arithmetic.
- A scenario that needs a new rule (fee schedule, assignment rule) names it under `config:`.

See `equity-001-round-trip.yaml` for the first full scenario.
