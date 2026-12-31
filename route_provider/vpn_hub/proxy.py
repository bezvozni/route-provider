"""The route provider's HTTP proxy: ``VPNHub.run`` serves ``proxy`` on ``proxy_port``.

A route that changes while the upstream connects is refused, and a changed route's
open connections close. Traffic is counted by the route's service. The request
is read and refused by ``shared/http_proxy.py``:
a 407 names the realm ``VPN Hub``, which the tunnel health probe depends on.
"""
from route_provider.network import open_upstream
from route_provider_client.network import close, headers, public_destination, relay
from route_provider.vpn_hub.routes import VPNHubError
from route_provider.shared.http_proxy import ProxyRequest, refuse


class Proxy:
    """The HTTP proxy of ``VPNHub``."""

    async def proxy(self, reader, writer):
        """One client connection on a route.

        The proxy takes the route id as the user name; a password, if sent, is ignored.
        Destinations are public addresses on ports 80 and 443."""
        remote = None
        provider = None
        connected = False
        counted = False
        try:
            request = ProxyRequest(await headers(reader))
            credentials = request.credentials()
            if credentials is None:
                raise VPNHubError('proxy_auth_required', 407)
            username, _ = credentials
            self.prune()
            provider = self.route(username)
            if provider is None:
                known = username in self.providers
                raise VPNHubError('route_unavailable', 503) if known else VPNHubError('unknown_route', 407)
            target = request.destination()
            if target is None:
                raise VPNHubError('invalid_proxy_request', 400)
            host, port, destination = target
            await public_destination(host, port)
            generation = provider.generation
            remote_reader, remote = await open_upstream(provider.upstream, host, port)
            # The route may have changed while the upstream connected.
            if provider.generation != generation or self.route(provider.id) is not provider:
                raise VPNHubError('route_changed')
            provider.writers.update((writer, remote))
            provider.connections += 1
            counted = True
            if request.method == 'CONNECT':
                writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                await writer.drain()
            else:
                path = destination.path or '/'
                if destination.query:
                    path += '?' + destination.query
                remote.write(request.forwarded(path))
                await remote.drain()
            connected = True
            # Traffic counts by route service.
            counter = self.traffic.setdefault(provider.service, {'up': 0, 'down': 0, 'connections': 0})
            counter['connections'] += 1
            # Relays until a side closes; a changed route closes the writers.
            await relay(reader, writer, remote_reader, remote, counter)
        except Exception as exc:
            if not connected:
                status = exc.status if isinstance(exc, VPNHubError) else 403 if isinstance(exc, ValueError) else 502
                await refuse(writer, status)
        finally:
            if counted:
                provider.connections -= 1
            await close(remote)
            await close(writer)
            if provider is not None:
                provider.writers.discard(writer)
                provider.writers.discard(remote)
