# route-provider

A service that gathers network routes, checked exit IPs from VPN providers and Tor, and hands
them out through one local HTTP API and one local HTTP proxy. It finds routes, measures their
latency and speed, watches their exit IPs and tells its clients when a route appears, changes
or goes away. It knows nothing about the sites its clients open and holds nothing for a client.

```
opera, psiphon, hide-me, proton, warp, tor  -->  routes  <--  clients
  one container each: finds and keeps exits       API 18889, proxy 18888
```

## What is here

| Path | What it is |
|---|---|
| [`route_provider/`](route_provider/README.md) | The server: the hub ([`vpn_hub/`](route_provider/vpn_hub/README.md)), the providers ([`providers/`](route_provider/providers/README.md)) and Tor ([`tor/`](route_provider/tor/README.md)). It runs from images; no consumer imports it. |
| `route_provider_client/` | The public client package `route-provider-client`, standard library only. The one thing consumers install. Its contract is [CONTRACT.md](CONTRACT.md). |
| `compose.yaml`, `Dockerfile`, `route_provider/**/Dockerfile` | The stack, one image per service |
| `deploy.py`, `deployment/` | Deploys pinned by digest, partial deploys, rollback: [DEPLOY.md](DEPLOY.md) |
| `ci/`, `tests/` | The check for every change: [CONTRIBUTING.md](CONTRIBUTING.md) |
| [`docs/adr/`](docs/adr/README.md) | Decisions, cited in the code as `D-NNN` |

## Quick start

An x86-64 host with Docker Engine 25 or later:

```bash
cp .env.example .env
docker compose -p route-provider up -d --build
curl -s http://127.0.0.1:18889/v1/routes
curl -s -X POST http://127.0.0.1:18889/v1/routes/next -H 'Content-Type: application/json' -d '{}'
```

The answer's `proxy_url` is an ordinary HTTP proxy. Neither port has a password: keep them on
`127.0.0.1`.

## Images and versions

CI publishes `ghcr.io/bezvozni/route-provider/{routes,opera,psiphon,hide-me,proton,warp,tor}` from
`main` (`sha-<commit>`, `latest`) and from `v*` tags. The packages follow the repository's
visibility: from a private repository, a host needs `docker login ghcr.io` or a local build
(`deploy.py deploy --build`). A `v*` tag also makes a GitHub release with the client wheel.

## Origin

The code was moved from [request-gateway](https://github.com/bezvozni/request-gateway), folder
`request_gateway/route_provider/` with the shared helpers, tests, images and deploy tool it
uses, at commit
[`b459a06`](https://github.com/bezvozni/request-gateway/tree/b459a06), with the deploy fixes of
[`a167554`](https://github.com/bezvozni/request-gateway/tree/a167554). Its earlier history stays
there. The move changed packaging and imports, not behaviour
([ADR-0157](docs/adr/0157-own-repository-and-a-public-client-package.md)). The licence is the
same, [MIT](LICENSE).

## Third-party distribution

The project's MIT license covers its own code. Executable notices, pinned source references
and Psiphon corresponding-source delivery are in [third_party/](third_party/README.md).
See [SECURITY.md](SECURITY.md) for reporting and authorization boundaries.
