# ADR-0157: The route provider has its own repository and a public client package

- **Status:** Accepted
- **Date:** 2026-12-31
- **Decided by:** the maintainer
- **Cited as:** `D-157`

## Context

The route provider lived in request-gateway as a folder. Its code knew nothing of the gateway, but
its release did not stand alone: one tag, one CI and one deploy for everything, so every commit to
the gateway gave the provider new image digests and a full deploy restarted it. The gateway and its
solver entry in turn imported modules from the middle of the server.

## Decision

- **The server lives only here**, with its tests, images, CI and deploy. No consumer imports it,
  and no consumer's build needs its sources.
- **Consumers get a public package**, `route-provider-client`: the API client, the follower of the
  stream, the source rules and four relay helpers. It needs the standard library only and is
  installed alone, pinned by hash. What it promises is `CONTRACT.md`.
- **The server imports the client package, never the reverse.** The code both sides need (reading a
  head, relaying, the public-destination check, the source rules, domain matching, a JSON call) has
  one owner, the client, since only it is installed on both sides.
- **There is no common helpers package.** The server keeps the few helpers it uses in
  `route_provider/shared/`; the gateway keeps its own. The proxy realm is a protocol string, fixed by
  the contract, not by shared code.
- **The provider catalogue comes from the server**, in `GET /v1/status`: the client no longer reads
  the providers' folders.
- **Names seen by the shared telemetry stay** (`gateway.route.*`, the logger `request_gateway`, the
  service `vpn-hub`), so existing dashboards keep working.
- **History is not moved.** The README names the source commit.

## Alternatives

- A module inside request-gateway with a release of its own: it would decouple the images, but not
  the repository's CI, tags and rules, and imports into the server would stay one line away.
- Consumers keep a copy of the network helpers: two owners of an address check.
- The client in a third repository: one more release for a package that changes with the API.
- The client generated from an API description: the stream and the follower would stay by hand.

## Consequences

- **Pros:** the provider is released and rolled back by itself; a consumer's build cannot reach
  into the server; the contract is written down and tested.
- **Costs:** a change of the contract takes two pull requests, here first. The stacks start in an
  order, since this one creates the network. While this repository is private, its images need a
  login, and a public consumer has to vendor the client wheel.

## Verification

- `tests/integration/test_boundary.py` — `BoundaryTests` (the layers; the client runs without the
  server and its dependencies)
- `tests/integration/test_contract.py` — the public client against the real server
- `tests/integration/test_images.py` — every image carries the modules it runs
- `ci/conventions.py` — the layer rule, run by `check.py --quick`
