"""CONTRACT.md against the real server: what the public client gets from the HTTP API, the
stream and the proxy (D-157). A consumer's stub is written from the same file, so a change
that fails here changes the contract and needs a new version of it."""
import asyncio
import base64
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
import urllib.error

from aiohttp.test_utils import TestServer

import route_provider_client
from route_provider_client import RouteFollower, VPNHubClient, public_destination, serves
from route_provider.vpn_hub.server import VPNHub

from tests.support.hub import settle_check_save

FIELDS = {'id', 'service', 'exit_ip', 'latency_ms', 'ends_at', 'proxy_url'}


class ContractTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.hub = VPNHub({'providers': [
            {'id': f'opera-{n}', 'service': 'opera', 'upstream': f'http://127.0.0.1:{21000 + n}'}
            for n in (1, 2)]}, Path(temp.name))
        self.addAsyncCleanup(settle_check_save, self.hub)
        for n, provider in enumerate(self.hub.providers.values(), 1):
            provider.healthy, provider.exit_ip, provider.latency_ms = True, f'8.8.8.{n}', 100 * n
        self.port = 0
        self.api = await self.serve()
        self.client = VPNHubClient(str(self.api.make_url('')))

    async def serve(self):
        server = TestServer(self.hub.api_app(), port=self.port)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.port = server.port
        return server

    async def refused(self, call, *args, **kwargs):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            await asyncio.to_thread(call, *args, **kwargs)
        with caught.exception as error:
            return error.code, json.load(error), error.headers.get('Retry-After')

    async def test_next_list_and_get_give_the_same_route(self):
        given = await asyncio.to_thread(self.client.next)
        self.assertEqual(set(given), FIELDS)
        self.assertEqual((given['id'], given['exit_ip'], given['ends_at']), ('opera-1', '8.8.8.1', None))
        self.assertTrue(given['proxy_url'].startswith('http://opera-1@127.0.0.1:'))
        listing = await asyncio.to_thread(self.client.routes)
        self.assertEqual(set(listing), {'ready', 'routes'})
        self.assertIsInstance(listing['ready'], bool)
        self.assertEqual(listing['routes'][0], given)
        self.assertEqual(await asyncio.to_thread(self.client.route, 'opera-1'), given)
        # A round: the next call gives the next route, and the round starts again.
        self.assertEqual((await asyncio.to_thread(self.client.next))['id'], 'opera-2')
        self.assertEqual((await asyncio.to_thread(self.client.next))['id'], 'opera-1')

    async def test_a_route_that_is_not_listed_is_none(self):
        self.assertIsNone(await asyncio.to_thread(self.client.route, 'no-such'))
        self.hub.providers['opera-1'].healthy = False
        self.assertIsNone(await asyncio.to_thread(self.client.route, 'opera-1'))

    async def test_exclude_takes_ids_services_and_exits(self):
        self.assertEqual((await asyncio.to_thread(self.client.next, exclude=('opera-1',)))['id'], 'opera-2')
        self.assertEqual((await asyncio.to_thread(self.client.next, exclude=('8.8.8.2',)))['id'], 'opera-1')
        self.assertEqual(await self.refused(self.client.next, exclude=('opera',)),
                         (503, {'error': 'no_healthy_provider'}, '5'))

    async def test_errors_are_codes(self):
        self.assertEqual((await self.refused(self.client.next, source='no-such'))[:2],
                         (400, {'error': 'unknown_source'}))
        self.assertEqual((await self.refused(self.client.next, source='No such'))[:2],
                         (400, {'error': 'invalid_source'}))
        self.assertEqual((await self.refused(self.client.call, 'POST', '/v1/routes/next', {'exclude': 'opera'}))[:2],
                         (400, {'error': 'invalid_exclude'}))
        # A key the server does not know is ignored.
        self.assertEqual(set(await asyncio.to_thread(self.client.call, 'POST', '/v1/routes/next', {'later': 1})),
                         FIELDS)
        # Leases, renewals and releases do not exist.
        for path in ('/v1/leases', '/v1/routes/opera-1/release', '/v1/routes/opera-1/renew'):
            self.assertEqual((await self.refused(self.client.call, 'POST', path, {}))[0], 404)

    async def test_the_stream_starts_over_with_a_snapshot_after_a_loss(self):
        stop, events, came = threading.Event(), [], threading.Condition()

        def seen(kind, data):
            with came:
                events.append((kind, data))
                came.notify_all()

        async def until(kind, count=1):
            def wait():
                with came:
                    return came.wait_for(lambda: sum(k == kind for k, _ in events) >= count, 10)
            self.assertTrue(await asyncio.to_thread(wait), f'{kind}: {[k for k, _ in events]}')

        follower = RouteFollower(self.client, on_event=seen).start()
        self.addCleanup(stop.set)
        self.addCleanup(follower.close)
        await until('snapshot')
        kind, first = events[0]
        self.assertEqual((kind, set(first)), ('snapshot', {'version', 'ready', 'routes'}))
        self.assertEqual({route['id'] for route in first['routes']}, {'opera-1', 'opera-2'})
        # An exit IP moves, then a route goes.
        self.hub.providers['opera-1'].exit_ip = '8.8.8.9'
        self.hub.route_stream.refresh()
        await until('changed')
        self.hub.providers['opera-2'].healthy = False
        self.hub.route_stream.refresh()
        await until('removed')
        changed, removed = events[1][1], events[2][1]
        self.assertEqual((set(changed), changed['route']['exit_ip']), ({'version', 'route'}, '8.8.8.9'))
        self.assertEqual(removed, {'version': first['version'] + 2, 'id': 'opera-2'})
        self.assertEqual(set(follower.table()[1]), {'opera-1'})
        # The provider goes away: the copy is not given out as current.
        for watcher in tuple(self.hub.route_stream.watchers):
            watcher.end('stopping')
        await self.api.close()
        await until('lost')
        self.assertIsNone(follower.table())
        # Missed meanwhile: one route went, one came back. There is no replay, only the list.
        self.hub.providers['opera-1'].healthy = False
        self.hub.providers['opera-2'].healthy = True
        await self.serve()
        await until('snapshot', 2)
        self.assertEqual({kind for kind, _ in events[3:]}, {'lost', 'snapshot'})
        self.assertEqual(set(follower.table()[1]), {'opera-2'})
        follower.close()
        for watcher in tuple(self.hub.route_stream.watchers):
            watcher.end('stopping')
        await asyncio.to_thread(follower.thread.join, 10)

    async def test_the_proxy_url_follows_the_address_of_the_api(self):
        view = self.hub.route_view(self.hub.providers['opera-1'])
        host = VPNHubClient('http://127.0.0.1:18889')
        inside = VPNHubClient('http://routes:18889', proxy_port=18888)
        self.assertEqual(host._relocate(view), view)
        moved = inside._relocate(view)
        self.assertEqual((moved['proxy_url'], moved['host_proxy_url']),
                         ('http://opera-1@routes:18888', view['proxy_url']))

    async def test_the_proxy_knows_a_route_by_its_user_name(self):
        async def ask(user):
            server = await asyncio.start_server(self.hub.proxy, '127.0.0.1', 0)
            async with server:
                reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname()[:2])
                token = base64.b64encode(f'{user}:'.encode()).decode()
                writer.write(f'CONNECT 1.1.1.1:443 HTTP/1.1\r\nHost: 1.1.1.1:443\r\n'
                             f'Proxy-Authorization: Basic {token}\r\n\r\n'.encode())
                head = (await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 10)).decode()
                writer.close()
                await writer.wait_closed()
                return head

        unknown = await ask('no-such')
        self.assertIn(' 407 ', unknown.splitlines()[0])
        self.assertIn('realm="VPN Hub"', unknown)
        self.hub.providers['opera-1'].healthy = False
        self.assertIn(' 503 ', (await ask('opera-1')).splitlines()[0])


class HelperContractTests(unittest.IsolatedAsyncioTestCase):
    """The destination check a consumer runs at its own boundary."""

    async def resolved(self, address, host='site.example', port=443, domains=('site.example',)):
        async def getaddrinfo(*_args, **_kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (address, port))]
        loop = asyncio.get_running_loop()
        original, loop.getaddrinfo = loop.getaddrinfo, getaddrinfo
        try:
            return await public_destination(host, port, domains)
        finally:
            loop.getaddrinfo = original

    async def test_only_the_given_domains_ports_and_public_addresses_pass(self):
        await self.resolved('1.1.1.1')
        await self.resolved('1.1.1.1', host='sub.site.example')
        for refused in ({'host': 'other.example'}, {'host': 'evilsite.example'}, {'port': 22}):
            with self.subTest(refused), self.assertRaisesRegex(ValueError, 'denied_destination'):
                await self.resolved('1.1.1.1', **refused)
        for private in ('127.0.0.1', '10.0.0.1', '192.168.1.1', '169.254.169.254', '100.64.0.1'):
            with self.subTest(private), self.assertRaisesRegex(ValueError, 'denied_destination'):
                await self.resolved(private)

    def test_serves_follows_the_choice_of_source(self):
        self.assertTrue(serves({'service': 'tor'}, ('trends.google.com',)))
        self.assertFalse(serves({'service': 'tor'}, ('site.example',)))
        self.assertTrue(serves({'service': 'opera'}, ('site.example',)))

    def test_the_public_names(self):
        self.assertEqual(route_provider_client.__all__, [
            'RouteFollower', 'VPNHubClient', 'close', 'headers', 'public_destination', 'relay', 'serves'])


if __name__ == '__main__':
    unittest.main()
