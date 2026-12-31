"""The route provider stands alone, and so does its client (D-131, D-157).

The server imports no consumer. The client package, which consumers install without the
server, runs with the server, aiohttp and OpenTelemetry absent.
"""
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest

from ci import conventions
import route_provider
import route_provider_client

from tests.support import ROOT

ABSENT = '''
import importlib.abc
import sys

class Absent(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in {names}:
            raise ModuleNotFoundError(f'{{name}} is absent here', name=name)
        return None

sys.meta_path.insert(0, Absent())
'''


def run(names, script):
    """Run ``script`` where importing any package of ``names`` fails."""
    done = subprocess.run(
        [sys.executable, '-X', 'utf8', '-B', '-c', ABSENT.format(names=names) + textwrap.dedent(script)], cwd=ROOT,
        env={**os.environ, 'PYTHONPATH': str(ROOT)}, capture_output=True, text=True, timeout=120, check=False)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    return done.stdout


class BoundaryTests(unittest.TestCase):
    """No server code in the client, no consumer in either (D-131, D-157)."""

    def test_the_layers_hold(self):
        for package in (route_provider, route_provider_client):
            folder = Path(package.__file__).resolve().parent
            files = [path for path in folder.rglob('*.py') if 'state' not in path.parts]
            self.assertTrue(files)
            found = conventions.problems(ROOT, files, known_long={})
            self.assertEqual([line for line in found if 'may not import' in line], [])

    def test_the_client_runs_without_the_server_and_its_dependencies(self):
        out = run(('route_provider', 'aiohttp', 'opentelemetry', 'requests'), '''
            import asyncio
            import route_provider_client as client
            for name in client.__all__:
                assert getattr(client, name) is not None
            assert client.VPNHubClient('http://routes:18889', proxy_port=18888).proxy_port == 18888
            assert client.serves({'service': 'tor'}, ('trends.google.com',))
            try:
                asyncio.run(client.public_destination('127.0.0.1', 443))
            except ValueError as error:
                print(error)
        ''')
        self.assertEqual(out.strip(), 'denied_destination')


if __name__ == '__main__':
    unittest.main()
