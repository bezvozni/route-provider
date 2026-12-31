"""The client package: where it finds the provider, its copy of the route list, JSON over
HTTP with its spans, and domains."""
import io
import os
import unittest
from unittest.mock import patch
import urllib.error

from opentelemetry.trace import SpanKind
from opentelemetry.trace import StatusCode

from route_provider_client import RouteFollower, VPNHubClient, domains, http_json

from tests.support.telemetry import spans


class HubAddressTests(unittest.TestCase):
    def test_default_stays_on_loopback_without_rewriting(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('VPN_HUB_URL', None)
            client = VPNHubClient()
        self.assertEqual(client.api_url, 'http://127.0.0.1:18889')
        route = {'id': 'warp', 'proxy_url': 'http://warp@127.0.0.1:18888'}
        self.assertEqual(client._relocate(route), route)

    def test_container_address_moves_only_the_proxy_host(self):
        with patch.dict(os.environ, {'VPN_HUB_URL': 'http://host.docker.internal:18889/'}):
            client = VPNHubClient()
        self.assertEqual(client.api_url, 'http://host.docker.internal:18889')
        body = {'ready': True, 'routes': [{'id': 'warp', 'proxy_url': 'http://warp@127.0.0.1:18888',
                                           'exit_ip': '127.0.0.1'}],
                'speed_url': 'http://speed.example:8080/'}
        moved = client._relocate(body)
        self.assertEqual(moved['routes'][0]['proxy_url'], 'http://warp@host.docker.internal:18888')
        self.assertEqual((moved['routes'][0]['id'], moved['routes'][0]['exit_ip']), ('warp', '127.0.0.1'))
        # Only a route's proxy is on the provider's loopback: other addresses stay.
        self.assertEqual(moved['speed_url'], body['speed_url'])

    def test_compose_client_uses_the_proxys_own_port_and_keeps_the_hosts(self):
        # The route provider reports the published port; inside Compose the proxy listens on 18888.
        with patch.dict(os.environ, {'VPN_HUB_URL': 'http://routes:18889', 'VPN_HUB_PROXY_PORT': '18888'}):
            client = VPNHubClient()
        route = client._relocate({'id': 'warp', 'proxy_url': 'http://warp@127.0.0.1:28888'})
        self.assertEqual(route['proxy_url'], 'http://warp@routes:18888')
        # The address a client on the host uses, for whoever hands the route on.
        self.assertEqual(route['host_proxy_url'], 'http://warp@127.0.0.1:28888')
        for bad in ('0', '70000', 'port'):
            with self.subTest(bad=bad), patch.dict(os.environ, {'VPN_HUB_PROXY_PORT': bad}):
                with self.assertRaises(ValueError):
                    VPNHubClient('http://routes:18889')


class RouteFollowerTests(unittest.TestCase):
    """A client's copy of the route list follows the stream (D-155)."""

    def test_the_copy_follows_the_events_and_is_none_while_down(self):
        follower = RouteFollower(hub=None)
        self.assertIsNone(follower.table())
        follower.apply('snapshot', {'version': 4, 'ready': False,
                                    'routes': [{'id': 'a', 'exit_ip': '1.1.1.1'}, {'id': 'b', 'exit_ip': '2.2.2.2'}]})
        follower.apply('changed', {'version': 5, 'route': {'id': 'a', 'exit_ip': '1.1.1.9'}})
        follower.apply('removed', {'version': 6, 'id': 'b'})
        follower.apply('added', {'version': 7, 'route': {'id': 'c', 'exit_ip': '3.3.3.3'}})
        follower.apply('ready', {'version': 8, 'ready': True})
        self.assertEqual(follower.table(), (True, {'a': {'id': 'a', 'exit_ip': '1.1.1.9'},
                                                   'c': {'id': 'c', 'exit_ip': '3.3.3.3'}}))
        follower.apply('lost', {'error': 'closed'})
        self.assertIsNone(follower.table())


class HTTPJSONTests(unittest.TestCase):
    def test_a_call_sends_json_and_reads_json(self):
        sent = {}

        class Opener:
            def open(self, request, timeout):
                sent.update(url=request.full_url, method=request.get_method(), body=request.data,
                            type=request.get_header('Content-type'), timeout=timeout)
                return io.BytesIO(b'{"ok": true}')

        self.assertEqual(http_json.call(Opener(), 'POST', 'http://api/v1/x', {'a': 1}, timeout=5), {'ok': True})
        self.assertEqual(sent, {'url': 'http://api/v1/x', 'method': 'POST', 'body': b'{"a": 1}',
                                'type': 'application/json', 'timeout': 5})

    def test_the_opener_ignores_proxy_variables(self):
        with patch.dict(os.environ, {'HTTP_PROXY': 'http://127.0.0.1:9', 'http_proxy': 'http://127.0.0.1:9'}):
            opener = http_json.opener()
        # The environment's proxy would install a ProxyHandler with it; an empty one has nothing to open.
        self.assertEqual([h for h in opener.handlers if type(h).__name__ == 'ProxyHandler'], [])


class HTTPJSONSpanTests(unittest.TestCase):
    """A call between our services is a CLIENT span that hands its trace on (D-156)."""

    def setUp(self):
        self.spans = spans()
        self.spans.clear()

    @staticmethod
    def opener(status=200, error=None):
        sent = {}

        class Answer(io.BytesIO):
            def __init__(self):
                super().__init__(b'{"ok": true}')
                self.status = status

        class Opener:
            def open(self, request, timeout):
                sent.update(request.header_items())
                if error is not None:
                    raise error
                return Answer()
        return Opener(), sent

    def test_a_call_is_named_by_its_template_and_carries_the_trace(self):
        opener, sent = self.opener(status=201)
        self.assertEqual(http_json.call(opener, 'DELETE', 'http://routes:18889/v1/routes/route-secret', timeout=5,
                                        template='/v1/routes/{id}'), {'ok': True})
        span, = self.spans.get_finished_spans()
        self.assertEqual((span.name, span.kind), ('DELETE /v1/routes/{id}', SpanKind.CLIENT))
        self.assertEqual(dict(span.attributes), {
            'http.request.method': 'DELETE', 'server.address': 'routes', 'server.port': 18889,
            'url.template': '/v1/routes/{id}', 'http.response.status_code': 201})
        # The called service continues this trace.
        self.assertIn(format(span.context.trace_id, '032x'), sent['Traceparent'])

    def test_an_error_answer_marks_the_span_with_its_status(self):
        url = 'http://routes:18889/v1/routes/next'
        opener, _ = self.opener(error=urllib.error.HTTPError(url, 503, 'busy', {}, io.BytesIO(b'{}')))
        with self.assertRaises(urllib.error.HTTPError):
            http_json.call(opener, 'POST', url, {}, timeout=5, template='/v1/routes/next')
        span, = self.spans.get_finished_spans()
        self.assertEqual((span.attributes['http.response.status_code'], span.attributes['error.type']), (503, '503'))
        self.assertEqual(span.status.status_code, StatusCode.ERROR)

    def test_a_call_without_a_template_is_named_by_its_method_only(self):
        opener, _ = self.opener()
        http_json.call(opener, 'GET', 'http://routes:18889/v1/routes/route-secret', timeout=5)
        span, = self.spans.get_finished_spans()
        self.assertEqual(span.name, 'GET')
        self.assertNotIn('route-secret', repr(dict(span.attributes)))


class DomainTests(unittest.TestCase):
    def test_a_domain_is_compared_in_one_form(self):
        self.assertEqual(domains.normalize(' WWW.Example.COM. '), 'www.example.com')
        self.assertEqual(domains.normalize('bücher.de'), 'xn--bcher-kva.de')
        with self.assertRaises(UnicodeError):
            domains.normalize('a..b')

    def test_a_list_of_names(self):
        self.assertEqual(domains.names(None), ())
        self.assertEqual(domains.names(['Upwork.com.', 'www.upwork.com']), ('upwork.com', 'www.upwork.com'))
        for bad in (['a/b'], ['a:443'], ['*.a'], [' '], ['a'] * 65):
            with self.subTest(bad=bad):
                self.assertIsNone(domains.names(bad))

    def test_a_host_is_under_its_domain_and_its_subdomains_only(self):
        self.assertTrue(domains.under('upwork.com', 'upwork.com'))
        self.assertTrue(domains.under('www.upwork.com', 'upwork.com'))
        self.assertFalse(domains.under('evilupwork.com', 'upwork.com'))
        self.assertTrue(domains.under_any('trends.google.com', ('fiverr.com', 'google.com')))
        self.assertFalse(domains.under_any('google.com', ()))


if __name__ == '__main__':
    unittest.main()
