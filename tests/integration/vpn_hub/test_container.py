"""What the Hub accepts as an upstream in a container and outside one."""
import contextlib
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from route_provider.vpn_hub.server import VPNHub, VPNHubError


class HubContainerConfigTests(unittest.TestCase):
    def test_private_upstreams_blocked_by_default_and_allowed_on_opt_in(self):
        with tempfile.TemporaryDirectory() as root:
            base = {'providers': [{'id': 'opera-eu', 'service': 'opera', 'upstream': 'http://opera:18081'}]}
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop('VPN_HUB_ALLOW_PRIVATE_UPSTREAMS', None)
                with self.assertRaisesRegex(ValueError, 'upstream_must_be_loopback'):
                    VPNHub(base, root=root)
            with patch.dict(os.environ, {'VPN_HUB_ALLOW_PRIVATE_UPSTREAMS': '1', 'VPN_HUB_HOST': '0.0.0.0'}):
                hub = VPNHub(base, root=root)
                self.assertEqual(hub.bind_host, '0.0.0.0')
                self.assertIn('opera-eu', hub.providers)
            # Dotted external hostnames and public IPs remain rejected even with opt-in.
            with patch.dict(os.environ, {'VPN_HUB_ALLOW_PRIVATE_UPSTREAMS': '1'}):
                for bad in ('http://example.com:8080', 'http://8.8.8.8:8080'):
                    with self.assertRaisesRegex(ValueError, 'upstream_must_be_loopback'):
                        VPNHub({'providers': [{'id': 'bad', 'upstream': bad}]}, root=root)

    def test_providers_send_container_upstreams_and_never_a_command(self):
        # The providers send their routes: a container's name is an upstream there,
        # a program to run never is.
        with tempfile.TemporaryDirectory() as root:
            with patch.dict(os.environ, {'VPN_HUB_ALLOW_PRIVATE_UPSTREAMS': '1'}):
                hub = VPNHub({'providers': []}, root=root)
            with patch.object(hub, 'watch_route'), patch.object(hub, 'schedule_check_save'), \
                    contextlib.redirect_stdout(io.StringIO()):
                hub.apply_pushed_routes('psiphon', [{'id': 'ps-0', 'upstream': 'http://psiphon:18100'}])
                self.assertEqual(hub.providers['ps-0'].service, 'psiphon')
                with self.assertRaises(VPNHubError) as caught:
                    hub.apply_pushed_routes('psiphon', [
                        {'id': 'bad-cmd', 'upstream': 'http://127.0.0.1:18100', 'command': ['sh', '-c', 'id']}])
            self.assertEqual(caught.exception.code, 'invalid_route')
            self.assertNotIn('bad-cmd', hub.providers)


if __name__ == '__main__':
    unittest.main()
