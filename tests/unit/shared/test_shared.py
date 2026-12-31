"""The shared helpers: each one as its callers rely on it."""
import asyncio
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from route_provider.shared import aio, env, files, http_json, http_proxy, jsonlog


def head(*lines):
    return ('\r\n'.join(lines) + '\r\n\r\n').encode('latin-1')


def basic(user, password):
    return 'Proxy-Authorization: Basic ' + base64.b64encode(f'{user}:{password}'.encode()).decode()


class ProxyRequestTests(unittest.TestCase):
    def test_a_connect_request_names_its_host_port_and_credentials(self):
        request = http_proxy.ProxyRequest(head('CONNECT www.upwork.com:443 HTTP/1.1', 'Host: x', basic('r1', 'pw')))
        self.assertEqual((request.method, request.target, request.version),
                         ('CONNECT', 'www.upwork.com:443', 'HTTP/1.1'))
        self.assertEqual(request.credentials(), ('r1', 'pw'))
        self.assertEqual(request.destination()[:2], ('www.upwork.com', 443))

    def test_an_absolute_form_request_defaults_to_port_80(self):
        request = http_proxy.ProxyRequest(head('GET http://example.com/a?b=1 HTTP/1.1'))
        host, port, parts = request.destination()
        self.assertEqual((host, port, parts.path, parts.query), ('example.com', 80, '/a', 'b=1'))

    def test_no_credentials_are_none_and_bad_ones_raise(self):
        self.assertIsNone(http_proxy.ProxyRequest(head('CONNECT a:443 HTTP/1.1')).credentials())
        self.assertIsNone(http_proxy.ProxyRequest(
            head('CONNECT a:443 HTTP/1.1', 'Proxy-Authorization: Bearer x')).credentials())
        with self.assertRaises(ValueError):
            http_proxy.ProxyRequest(head('CONNECT a:443 HTTP/1.1', 'Proxy-Authorization: Basic !!')).credentials()
        with self.assertRaises(ValueError):
            http_proxy.ProxyRequest(head('garbage'))

    def test_requests_a_proxy_does_not_carry_have_no_destination(self):
        for line in ('GET https://example.com/ HTTP/1.1', 'GET http://u:p@example.com/ HTTP/1.1',
                     'TRACE http://example.com/ HTTP/1.1', 'GET /relative HTTP/1.1'):
            with self.subTest(line=line):
                self.assertIsNone(http_proxy.ProxyRequest(head(line)).destination())

    def test_the_head_sent_on_drops_the_proxy_headers(self):
        request = http_proxy.ProxyRequest(head('GET http://example.com/a HTTP/1.1', 'Host: example.com',
                                               basic('r1', ''), 'Proxy-Connection: keep-alive',
                                               'Connection: keep-alive', 'Accept: */*'))
        self.assertEqual(request.forwarded('/a'),
                         b'GET /a HTTP/1.1\r\nHost: example.com\r\nAccept: */*\r\nConnection: close\r\n\r\n')
        self.assertEqual(request.forwarded('http://example.com/a', 'Proxy-Authorization: Basic cjE6\r\n'),
                         b'GET http://example.com/a HTTP/1.1\r\nHost: example.com\r\nAccept: */*\r\n'
                         b'Proxy-Authorization: Basic cjE6\r\nConnection: close\r\n\r\n')

    def test_a_407_names_the_realm_and_other_refusals_do_not(self):
        self.assertEqual(http_proxy.refusal(407),
                         b'HTTP/1.1 407 Proxy Error\r\nProxy-Authenticate: Basic realm="VPN Hub"\r\n'
                         b'Content-Length: 0\r\nConnection: close\r\n\r\n')
        self.assertEqual(http_proxy.refusal(403),
                         b'HTTP/1.1 403 Proxy Error\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')

    def test_a_refusal_to_a_client_that_left_is_no_error(self):
        class Gone:
            def __init__(self):
                self.sent = b''

            def write(self, data):
                self.sent += data

            async def drain(self):
                raise ConnectionResetError()

        writer = Gone()
        asyncio.run(http_proxy.refuse(writer, 502))
        self.assertTrue(writer.sent.startswith(b'HTTP/1.1 502 '))


class EnvTests(unittest.TestCase):
    def test_flags_integers_and_lists(self):
        values = {'A': ' On ', 'B': 'no', 'N': '99', 'L': ' a, ,b '}
        self.assertTrue(env.env_bool(values, 'A', False))
        self.assertFalse(env.env_bool(values, 'B', True))
        self.assertTrue(env.env_bool(values, 'MISSING', True))
        self.assertEqual(env.env_int(values, 'N', 1, 0, 32), 32)
        self.assertEqual(env.env_int(values, 'MISSING', 7, 0, 32), 7)
        self.assertEqual(env.env_list(values, 'L', 'x'), ['a', 'b'])
        self.assertEqual(env.env_list(values, 'MISSING', 'x,y'), ['x', 'y'])

    def test_a_port_is_1_to_65535(self):
        self.assertEqual([env.tcp_port(v) for v in ('1', 65535, '18888')], [1, 65535, 18888])
        self.assertEqual([env.tcp_port(v) for v in ('0', '65536', '-1', 'http', '', ' 1')], [None] * 6)


class JSONLogTests(unittest.TestCase):
    def test_one_line_per_event(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            jsonlog.event('hub', 'listening', api_port=18889)
            jsonlog.emit({'provider': 'tor', 'event': 'é'}, ensure_ascii=False)
            jsonlog.emit({'detail': 'é'})
            jsonlog.event('hub', 'renamed', name='a', component='b')    # field names are free
        self.assertEqual(out.getvalue().splitlines(), [
            '{"hub": "listening", "api_port": 18889}', '{"provider": "tor", "event": "é"}',
            '{"detail": "\\u00e9"}', '{"hub": "renamed", "name": "a", "component": "b"}'])

    def test_an_event_goes_to_logging_too(self):
        """The shared telemetry gets the events through ``logging`` (D-156)."""
        with contextlib.redirect_stdout(io.StringIO()), self.assertLogs('request_gateway.hub', 'INFO') as logs:
            jsonlog.event('hub', 'provider_routes', provider='psiphon', added=2, sizes={'a': 1}, detail=None)
        record, = logs.records
        self.assertEqual(record.getMessage(), 'hub provider_routes')
        self.assertEqual({key: value for key, value in vars(record).items() if key.startswith('gateway.')},
                         {'gateway.hub.provider': 'psiphon', 'gateway.hub.added': 2, 'gateway.hub.sizes': '{"a": 1}'})


class FileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_a_write_replaces_the_whole_file_and_makes_its_folder(self):
        path = self.root / 'a' / 'b.json'
        files.write_atomic(path, 'first')
        files.write_atomic(path, b'second', mode=0o644)
        self.assertEqual(path.read_bytes(), b'second')
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ['b.json'])
        if os.name != 'nt':
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)

    def test_a_failed_write_keeps_the_old_file_and_no_temporary(self):
        path = self.root / 'b.json'
        files.write_atomic(path, 'old')
        with patch('route_provider.shared.files.os.replace', side_effect=OSError('disk')):
            with self.assertRaises(OSError):
                files.write_atomic(path, 'new')
        self.assertEqual(path.read_text(encoding='utf-8'), 'old')
        self.assertEqual([p.name for p in self.root.iterdir()], ['b.json'])

    def test_a_lock_held_elsewhere_is_none_until_released(self):
        path = self.root / 'slot.lock'
        first = files.try_lock(path)
        self.assertIsNotNone(first)
        self.assertIsNone(files.try_lock(path))
        first.close()
        again = files.try_lock(path)
        self.assertIsNotNone(again)
        again.close()


class ErrorAnswerTests(unittest.TestCase):
    def test_an_api_error_asks_to_retry_only_a_503(self):
        busy = http_json.error_response('no_healthy_provider', 503)
        self.assertEqual((busy.status, busy.headers.get('Retry-After')), (503, '5'))
        self.assertEqual(json.loads(busy.body), {'error': 'no_healthy_provider'})
        wrong = http_json.error_response('invalid_request', 400)
        self.assertEqual((wrong.status, wrong.headers.get('Retry-After')), (400, None))


class AsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_sigterm_calls_back_where_the_loop_can(self):
        if os.name == 'nt':
            aio.on_sigterm(lambda: None)  # nothing to register on Windows
            return
        import signal
        called = asyncio.Event()
        aio.on_sigterm(called.set)
        self.addCleanup(asyncio.get_running_loop().remove_signal_handler, signal.SIGTERM)
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(called.wait(), 2)


if __name__ == '__main__':
    unittest.main()
