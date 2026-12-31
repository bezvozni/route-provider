# The contract with consumers

What a consumer of the route provider may rely on: the HTTP API, the proxy and the Python
package `route-provider-client`. Anything else, the server's package included, may change
without notice. `tests/integration/test_contract.py` checks this file against the real server; a consumer keeps a
stub that answers the same way.

## Routes

A route is `{id, service, exit_ip, latency_ms, ends_at, proxy_url}`. `ends_at` (epoch seconds) is
null unless the provider gives the route an end.

| Call | Client | Answer |
|---|---|---|
| `POST /v1/routes/next` | `next(exclude=(), domains=(), source=None)` | The next listed route in a round |
| `GET /v1/routes` | `routes()` | `{"ready": bool, "routes": [...]}`: the routes that carry traffic now |
| `GET /v1/routes/{id}` | `route(id)` | The route, or `404 unknown_route` (`None` in the client) |
| `GET /v1/routes/watch` | `watch()`, `RouteFollower` | The list as a stream, below |

- **Nothing is held.** There are no leases, renewals or releases. A client uses a route while it
  is listed with the same `exit_ip`. When the exit changes or the route goes away, its open
  connections close; a connection never moves to another exit.
- `exclude` names route ids, services or exit IPs not to give now. `domains` only picks the
  source (Google: Tor first); it does not limit where traffic may go. `source` is `vpn` or `tor`.
- `ready` is true once every route had its first check and the providers had time to send.
  An empty list with `ready: false` means "not known yet", not "no routes".
- An error is `{"error": code}`. `503 no_healthy_provider`, with `Retry-After: 5`, says no route
  fits now; `400` (`invalid_exclude`, `invalid_source`, `unknown_source`, `invalid_request`) says
  the request is wrong. Unknown keys in a request are ignored.

## The stream

Server-Sent Events. Every event carries `version`, one higher than the event before it on the
same connection.

| Event | Data | Meaning |
|---|---|---|
| `snapshot` | `version`, `ready`, `routes` | The whole list. First on every connection |
| `added`, `changed` | `version`, `route` | One route, whole |
| `removed` | `version`, `id` | The route is gone |
| `ready` | `version`, `ready` | `ready` changed |

A comment line comes every 15 s. **After a reconnect there is a new snapshot and no replay** of
what was missed: a client replaces its copy. `watch()` reconnects by itself and yields
`("lost", {"error"})` when a connection ends; until the next snapshot the copy may be stale.
`RouteFollower.table()` is None then, and its user reads `routes()` instead.

## The proxy

An HTTP proxy, `CONNECT` included. The user name is the route id; there is no password. Unknown
id: `407` with the realm `VPN Hub`. Known but not listed: `503`. Destinations are public
addresses on ports 80 and 443 only.

## Addresses

The API and the proxy are two endpoints, and **there is no address that works everywhere**:

| Where the client runs | API (`VPN_HUB_URL`) | Proxy port (`VPN_HUB_PROXY_PORT`) |
|---|---|---|
| On the provider's host | `http://127.0.0.1:18889` (default) | unset: the route's `proxy_url` is right as it is |
| In a container on the network `ROUTES_NETWORK` | `http://routes:18889` | `18888` |
| Elsewhere | the address you published it on, never the open internet | the published port |

`127.0.0.1` in a container is that container. Away from the host, the client rewrites
`proxy_url` to the API's host and the given port and keeps the original in `host_proxy_url`.

## Helpers for a proxy in front of a route

`headers` (read a head, 20 s at most), `relay`, `close` and `public_destination`.
**The check stays at the consumer's boundary**: a service that lets others in must call
`public_destination(host, port, domains)` itself before it connects, with the domains
it let its caller in for. It raises `ValueError('denied_destination')` unless the host is one of
`domains` or under one, the port is 80 or 443, and every address it resolves to is public. With
no `domains` any public host passes. The provider's proxy
checks the address and the port again, but knows no consumer's domains.

`serves(route, domains)` says whether a client that names these domains could get this route.

## Versions

- The package follows semantic versioning (`route_provider_client.__version__`). A name leaving
  `__all__`, a changed signature or a changed meaning of a field is a major version. New fields
  and events' new keys are minor: a consumer ignores what it does not know.
- A server serves every client of the same major version. A server change that would break one
  goes out under `/v2` beside `/v1`.
- Pin both. Images: a digest, or `sha-<commit>`. The client: the wheel of a release, by sha256.
  A build is reproducible, so a vendored copy can be checked against its source:

```bash
pip install -r ci/requirements-build.txt
SOURCE_DATE_EPOCH=1798675200 python -m pip wheel --no-deps --no-build-isolation -w dist .
sha256sum dist/*.whl
```
