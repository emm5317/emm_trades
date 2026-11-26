# emm_trades

A personal US stocks-and-options trading simulator. Open an account with a bankroll, trade by
hand against replayed (later: live) market data, and see realistic fills, margin,
expirations and P&L. Built on [NautilusTrader](https://nautilustrader.io) 2.x, with market
data from Databento and a Next.js UI.

**Status:** Phase 0 (foundation). Interactive replay is proven ([Spike A](spikes/a_replay/README.md));
options at expiry is answered ([Spike B](spikes/b_options/README.md)); the margin spike is next.

- [Build plan](docs/PLAN.md): scope, architecture, roadmap, risks
- [Decision records](docs/adr/)
- [Golden scenarios](scenarios/README.md)
- [Next session handoff](docs/NEXT_SESSION.md)

## Quickstart

Requires [uv](https://docs.astral.sh/uv/) and Python 3.13.

```bash
make sync      # install the uv workspace (sim, api) incl. nautilus_trader==2.0.0rc9
make test      # unit tests + spike regression tests
make lint      # ruff check + format check
make spike-a   # re-run the interactive replay spike (~45s)
make spike-b   # re-run the options-at-expiry spike (<1s)
```

## Layout

| Path | What |
|------|------|
| `sim/` | `emm_sim`: session workers and engine glue |
| `api/` | `emm_api`: FastAPI REST + WebSockets |
| `web/` | Next.js app (week 2) |
| `scenarios/` | Hand-checked golden scenarios that gate every phase |
| `spikes/` | Time-boxed experiments with regression tests |
| `docs/` | Plan and ADRs |
| `infra/` | docker-compose (Postgres) and CI |

## License

This repository is MIT. NautilusTrader is LGPL-3.0 and is used as an unmodified dependency.
