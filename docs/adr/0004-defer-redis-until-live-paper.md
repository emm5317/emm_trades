# ADR 0004: Defer Redis until live paper trading (Phase 4)

- **Status:** Proposed (awaiting confirmation)
- **Date:** 2026-11-26

## Context

The original stack uses Redis pub/sub and streams between the API and session workers. With
one user and a handful of replay sessions, that is another service to run, configure and
debug before it pays for itself.

## Proposal

- Phases 1–3: the API process launches each session worker as a subprocess and talks to it
  over a local channel (multiprocessing pipes or a Unix socket carrying JSON or msgpack
  messages). The worker contract (command in, event/snapshot out) is defined as typed
  messages so the transport can be swapped.
- Phase 4: add Redis when live sandbox sessions need to outlive API restarts, or when more
  than one API process exists.

## Consequences

- `infra/docker-compose.yml` runs only Postgres for now.
- Keep the transport behind a small interface so moving to Redis later stays a local change.
