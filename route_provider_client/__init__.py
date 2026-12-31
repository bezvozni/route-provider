"""The public client of the route provider.

Everything a consumer may import is named here; the server's package, ``route_provider``, is
not for consumers. The contract behind these names is in ``CONTRACT.md``.

- ``VPNHubClient``: the API, ``next``, ``routes``, ``route`` and ``watch``.
- ``RouteFollower``: a copy of the route list kept by the stream.
- ``serves``: whether a client that names some domains could get a route.
- ``close``, ``headers``, ``public_destination``, ``relay``: for a proxy in front of a route.

It needs the standard library only. With OpenTelemetry installed, its calls are spans.
"""
from route_provider_client.client import VPNHubClient
from route_provider_client.follow import RouteFollower
from route_provider_client.network import close, headers, public_destination, relay
from route_provider_client.sources import serves

__version__ = '1.0.0'
__all__ = ['RouteFollower', 'VPNHubClient', 'close', 'headers', 'public_destination', 'relay', 'serves']
