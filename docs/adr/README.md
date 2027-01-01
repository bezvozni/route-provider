# Architecture Decision Records (ADR)

Consequential decisions of this repository, each tied to the tests that enforce it.

## How the code cites them

Code, tests and documents cite a decision as `D-NNN`. Its record is the file here with the same
number: `D-122` is [0122](0122-rotating-exits-are-not-pinned.md), ADR-0122. Records up to 0156 were
taken in request-gateway, where this code lived, and keep their numbers and words; paths in their
text are of that time, and `## Verification` names today's files. A number missing here is a
decision about the gateway, recorded there. A record's dated amendments say what changed since.

## Index

| ID | Status | Decision | Verification |
|---|---|---|---|
| [ADR-0118](0118-clients-exclude-routes-without-saying-why.md) | Accepted | Clients exclude routes without saying why | `tests/unit/vpn_hub/test_exclude.py`, `tests/integration/test_sources.py` |
| [ADR-0121](0121-no-tor-for-freelancehunt-and-upwork.md) | Accepted | No Tor for Freelancehunt and Upwork | `tests/integration/test_sources.py` |
| [ADR-0122](0122-rotating-exits-are-not-pinned.md) | Accepted | Routes of a service whose exit rotates are not pinned to their first IP | `ci/check.py`, `tests/integration/vpn_hub/test_hub.py` |
| [ADR-0124](0124-tor-is-its-own-provider-for-google.md) | Accepted | Tor is a provider of its own, for Google and not for the freelance sites | `tests/integration/test_sources.py`, `tests/integration/tor/test_circuits.py` |
| [ADR-0128](0128-one-package-and-local-http-apis.md) | Accepted | One package of layers, and clients only over local HTTP APIs | `ci/conventions.py`, `tests/integration/test_check.py` |
| [ADR-0131](0131-the-route-provider-stands-alone.md) | Accepted | The route provider stands alone for clients that need only a route | `tests/integration/vpn_hub/test_direct_routes.py`, `tests/integration/test_boundary.py`, `tests/container/routes_smoke.py` |
| [ADR-0132](0132-production-runs-from-its-own-checkout.md) | Accepted | Production runs from a checkout of its own, and a deploy is a separate step | `tests/integration/deployment/test_deploy.py`, `tests/container/deploy_smoke.py` |
| [ADR-0153](0153-one-route-provider-chooses-the-source.md) | Accepted | The route provider is one service, and it chooses the source | `tests/integration/test_sources.py` |
| [ADR-0154](0154-the-route-provider-holds-nothing.md) | Accepted | The route provider holds nothing; one IP per site is the session manager's rule | `tests/integration/vpn_hub/test_hub.py`, `tests/unit/vpn_hub/test_exclude.py`, `tests/integration/vpn_hub/test_direct_routes.py`, `tests/integration/deployment/test_deploy.py` |
| [ADR-0155](0155-the-route-provider-only-gathers-and-shows.md) | Accepted | The route provider only gathers and shows; providers send it their routes | `tests/integration/vpn_hub/test_provider_push.py`, `tests/integration/vpn_hub/test_route_stream.py`, `tests/integration/test_boundary.py`, `ci/conventions.py` |
| [ADR-0156](0156-the-services-send-opentelemetry-to-the-shared-collector.md) | Accepted | The services send OpenTelemetry to the shared collector | `tests/unit/vpn_hub/test_telemetry.py`, `tests/unit/shared/test_shared.py`, `tests/unit/test_client.py` |
| [ADR-0157](0157-own-repository-and-a-public-client-package.md) | Accepted | The route provider has its own repository and a public client package | `tests/integration/test_boundary.py`, `tests/integration/test_contract.py`, `tests/integration/test_images.py`, `ci/conventions.py` |
| [ADR-0158](0158-ship-third-party-distribution-notices.md) | Accepted | Ship third-party distribution notices | `tests/unit/test_distribution.py`, `tests/integration/test_images.py` |

What no test covers yet is listed at the end of each record's `## Verification`.

## Rules

1. A new ADR starts from [0000-template.md](0000-template.md) as `NNNN-short-title.md`, takes the
   next number after the highest here, and gets a row above with the same title and status as
   the record. Code cites it as `D-NNN` with the same number.
2. Status is one of the template's values: `Proposed`, `Accepted`, `Deprecated`, or
   `Superseded by ADR-NNNN`.
3. A record may carry an append-only `## Amendments` section of dated entries. Each entry says
   what changed and why, in a few lines. Earlier text and entries are never rewritten; a later
   change adds a new entry.
4. A decision that is reversed or replaced gets a new ADR, marked `Supersedes ADR-NNNN`, and the
   old one becomes `Superseded by ADR-NNNN`.
5. A record stands on its own: it describes a change in words, not by an issue or pull request
   number, and links only to other records and to files in this repository.
6. `## Verification` names, in backticks, the tests or checks that fail when the decision is
   broken, and each of those tests names the decision in its docstring or its class's. An ADR
   without one stays `Proposed`. Every ADR is listed in this index, and every file its
   `## Verification` names exists.
