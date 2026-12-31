# ADR-0128: One package of layers, and clients only over local HTTP APIs

- **Status:** Accepted
- **Date:** 2026-12-01
- **Decided by:** the maintainer
- **Cited as:** `D-128`

## Context

The code had grown in an older package where the gateway, the session service, the VPN Hub and
the solver sat side by side, some parts loose at its root. Collectors imported that package
directly, so any move of the code meant moving every collector with it.

## Decision

- All the code lives in one package, `request_gateway/`, with a subpackage per layer:
  collector → request gateway → session manager → route provider and solver.
- Clients use the layers only through their local HTTP APIs. They do not import the code, and
  the old roots do not come back. Consumers outside this repository change only in their own
  repositories.
- The services run as Docker containers.

## Alternatives

Moving the code only together with all its consumers: it kept the old layout in place for as long
as any consumer had not moved.

## Consequences

- **Pros:** the layers change without touching their clients; each service ships as an image.
- **Costs:** a client needs a running service even for one call.

## Amendments

- **2026-12-07:** the session service becomes `session_manager/`, beside `route_provider/`,
  `human_emulator/` (the solver) and `checkers/`; old copies are removed rather than moved. The
  solver is laid out by protection and service, and the sites' entries live with the session
  manager.
- **2026-12-09:** the layer rule is written down and checked. The gateway, `request_gateway/`,
  stands above `session_manager/`, which uses `route_provider/` (with `vpn_hub/`, `providers/`
  and `tor/`), `human_emulator/` and `checkers/`; `pinggy/` is the solver's entry; every layer
  may use `shared/`. A layer imports only the layers below it: `ALLOWED` in
  `request_gateway/conventions.py`, which `check.py --quick` enforces. The containers are
  `gateway`, `routes`, `tor`, `pinggy`, `edge` and one per VPN provider (`compose.yaml`).
- **2026-12-31** (ADR-0157): the route provider has a repository of its own. Consumers
  use its HTTP API, or the public client package `route_provider_client/` over it; the server's
  code stays closed to them.

## Verification

- `ci/conventions.py` — the layer rule, run by `check.py --quick`
- `tests/integration/test_check.py` — `ConventionsGuardTests` (an upward import fails the check)

The parts of this decision about the gateway, its sessions and the solver's entry are tested
in request-gateway, whose record has the same number.
