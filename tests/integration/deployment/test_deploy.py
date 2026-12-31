"""Tests for deploy.py and the deployment package: immutable release tracking, routes
replaced under live clients, partial deploys, failure recovery and the CLI run by its
path."""
from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import ClientSession, ClientTimeout, web
from aiohttp.test_utils import TestServer

import yaml

import deploy
from route_provider.vpn_hub import health as hub_health
from route_provider_client.client import VPNHubClient
from route_provider_client.network import headers
from route_provider.vpn_hub.server import VPNHub


def _fake_release(tag: str, suffix: str) -> dict[str, dict]:
    images = {}
    for svc in deploy.SERVICES:
        repo = f'ghcr.io/example/{deploy.SERVICE_REPOS[svc]}'
        digest = f'{repo}@sha256:{suffix * 64}'[: len(repo) + 7 + 64]
        images[svc] = {
            'ref': digest,
            'image_id': f'sha256:{suffix * 64}'[:71],
            'repo_digest': digest,
            'configured_image': f'{repo}:{tag}',
            'state': 'running',
            'health': 'healthy',
            'container_id': f'{svc[:4]}{suffix * 8}'[:12],
        }
    return images


class FakeDeploySystem:
    def __init__(self, root: Path, initial_running: dict[str, dict]):
        self.root = root
        self.private_dir = root
        self.registry = 'ghcr.io/example'
        self.default_release = 'latest'
        self.hub_api = 'http://127.0.0.1:18889'
        self.running = {svc: dict(info) for svc, info in initial_running.items()}
        self.available_by_release: dict[str, dict[str, dict]] = {}
        self.available_by_ref: dict[str, dict] = {}
        self.events: list[tuple] = []
        self.now_sec = 0.0
        self.pull_error: Exception | None = None
        self.sick_ref: str | None = None   # a routes image whose API never answers
        self.hub_api_down = False
        self.routes: list[dict] = []
        # What Compose does beside what it is asked: it recreates a container whose
        # environment changed and removes orphans.
        self.config = {svc: (info.get('ref'), None) for svc, info in initial_running.items()}
        self.recreated: list[str] = []
        self.orphans = {'neighbour'}
        self.up_fails_at: tuple[str, str] | None = None   # (service, ref) that cannot start
        for info in initial_running.values():
            if info.get('ref'):
                self.available_by_ref[info['ref']] = dict(info)

    def register_release(self, tag: str, images: dict[str, dict]) -> None:
        self.available_by_release[tag] = {svc: dict(info) for svc, info in images.items()}
        for info in images.values():
            self.available_by_ref[info['ref']] = dict(info)

    def sleep(self, seconds: float) -> None:
        self.now_sec += seconds

    def monotonic(self) -> float:
        return self.now_sec

    def now_iso(self) -> str:
        return '2026-12-02T00:00:00+00:00'

    def inspect_running(self) -> dict[str, dict]:
        return {svc: dict(info) for svc, info in self.running.items()}

    def inspect_image(self, image_ref: str) -> dict:
        if image_ref not in self.available_by_ref:
            raise deploy.DeployError(f'image not found locally: {image_ref}')
        return dict(self.available_by_ref[image_ref])

    def pull_release(self, release: str, services: tuple[str, ...] | None = None) -> None:
        self.events.append(('pull', release, services))
        if self.pull_error is not None:
            raise self.pull_error

    def build_release(self, release: str, services: tuple[str, ...] | None = None) -> None:
        self.events.append(('build', release, services))

    def resolve_release_images(self, release: str, services: tuple[str, ...] | None = None) -> dict[str, dict]:
        self.events.append(('resolve', release, services))
        if release not in self.available_by_release:
            raise deploy.DeployError(f'release not found: {release}')
        wanted = services or deploy.SERVICES
        return {svc: dict(self.available_by_release[release][svc]) for svc in wanted}

    def service_running(self, service: str) -> bool:
        return self.running.get(service, {}).get('state') == 'running'

    def up_services(
        self,
        services: list[str],
        pinned_images: dict[str, str],
        *,
        release: str,
        force_recreate: bool = False,
        remove_orphans: bool = False,
    ) -> None:
        if remove_orphans:
            self.orphans.clear()
        self.events.append(('up', tuple(services), dict(pinned_images), release))
        for svc in services:
            ref = pinned_images[svc]
            config = (ref, release if svc == 'routes' else None)
            if not force_recreate and self.config.get(svc) == config and self.service_running(svc):
                continue
            if self.up_fails_at == (svc, ref):
                self.running[svc] = {**self.available_by_ref[ref], 'state': 'created', 'health': None,
                                     'container_id': f'{svc}-failed'}
                raise deploy.DeployError(f'command failed (1): docker compose up: {svc}')
            self.config[svc] = config
            self.recreated.append(svc)
            src = self.available_by_ref[ref]
            self.running[svc] = {**src, 'state': 'running', 'health': 'healthy',
                                 'container_id': f'{svc}-{len(self.recreated)}'}
            if svc == 'routes':
                self.hub_api_down = ref == self.sick_ref

    def http(self, method: str, url: str, payload: dict | None = None, timeout: float = 10.0) -> tuple[int, object]:
        self.events.append(('http', method, url))
        if self.hub_api_down:
            return 0, None

        if url.endswith('/v1/status') and method == 'GET':
            return 200, {'providers': [], 'catalog': []}
        if url.endswith('/v1/routes') and method == 'GET':
            return 200, {'ready': True, 'routes': [dict(r) for r in self.routes]}
        return 404, None

    def hub_calls(self):
        """The route provider's API calls other than the health and status reads."""
        return [e for e in self.events if e[0] == 'http' and e[2].startswith(self.hub_api)
                and not e[2].endswith(('/v1/status', '/v1/routes'))]


class DeployManagerTests(unittest.TestCase):
    """A deploy records exact images, shows drift and rolls back by itself (D-132)."""

    def test_records_immutable_digests_and_previous_release_and_rollback_pins_exact_digests(self):
        v1 = _fake_release('v2026.12.01-1', '1')
        v2 = _fake_release('v2026.12.02-1', '2')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_fake = FakeDeploySystem(root, v1)
            sys_fake.register_release('v2026.12.01-1', v1)
            sys_fake.register_release('v2026.12.02-1', v2)
            mgr = deploy.DeployManager(system=sys_fake, logger=lambda _: None)

            # Deploy v2 -> records exact v2 digests in current and v1 digests in previous.
            res = mgr.deploy(release='v2026.12.02-1', poll_interval=0.1)
            self.assertEqual(res['current']['release'], 'v2026.12.02-1')
            self.assertEqual(res['previous']['release'], 'unrecorded')
            for svc in deploy.SERVICES:
                self.assertEqual(res['current']['images'][svc]['ref'], v2[svc]['ref'])
                self.assertEqual(res['previous']['images'][svc]['ref'], v1[svc]['ref'])

            # Status reports zero mismatches.
            st = mgr.status()
            self.assertEqual(st['mismatches'], [])
            self.assertEqual(st['recorded_current']['images']['routes']['ref'], v2['routes']['ref'])
            self.assertEqual(st['recorded_previous']['images']['routes']['ref'], v1['routes']['ref'])

            # Rollback pins exact v1 immutable digests.
            sys_fake.events.clear()
            rb = mgr.rollback(poll_interval=0.1)
            self.assertEqual(rb['current']['images']['routes']['ref'], v1['routes']['ref'])
            self.assertEqual(rb['previous']['images']['routes']['ref'], v2['routes']['ref'])
            up_events = [e for e in sys_fake.events if e[0] == 'up']
            self.assertEqual([e[1] for e in up_events], [deploy.START_ORDER])
            for up in up_events:
                for svc in deploy.SERVICES:
                    self.assertEqual(up[2][svc], v1[svc]['ref'])

    def test_mismatch_visible_before_any_stop_or_replacement(self):
        v1 = _fake_release('v1', 'a')
        v2 = _fake_release('v2', 'b')
        drifted_routes = _fake_release('manual', 'f')['routes']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_fake = FakeDeploySystem(root, v1)
            sys_fake.register_release('v1', v1)
            sys_fake.register_release('v2', v2)
            mgr = deploy.DeployManager(system=sys_fake, logger=lambda _: None)
            mgr.save_state({
                'current': {'release': 'v1', 'deployed_at': '2026-12-01T00:00:00+00:00',
                            'images': deploy._strip_runtime_fields(v1)},
                'previous': None,
            })
            # Simulate out-of-band manual container replacement of routes.
            sys_fake.running['routes'] = dict(drifted_routes)
            sys_fake.available_by_ref[drifted_routes['ref']] = dict(drifted_routes)

            st = mgr.status()
            self.assertTrue(any('routes:' in m and drifted_routes['ref'] in m for m in st['mismatches']))

            # With fail_on_mismatch=True, deploy aborts before touching anything.
            sys_fake.events.clear()
            with self.assertRaisesRegex(deploy.DeployError, 'mismatch'):
                mgr.deploy(release='v2', fail_on_mismatch=True, poll_interval=0.1)
            self.assertEqual(sys_fake.events, [])

            # Without fail_on_mismatch, drift is logged before deploy and actual live digest is saved in previous.
            logs = []
            mgr.log = logs.append
            res = mgr.deploy(release='v2', fail_on_mismatch=False, poll_interval=0.1)
            self.assertTrue(any('DRIFT DETECTED before deploy' in line for line in logs))
            self.assertEqual(res['previous']['images']['routes']['ref'], drifted_routes['ref'])

    def test_deploy_and_rollback_replace_routes_without_a_drain(self):
        """Nobody holds a route (D-154): compose replaces the route provider, nothing
        waits for it."""
        v1 = _fake_release('v1', '1')
        v2 = _fake_release('v2', '2')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_fake = FakeDeploySystem(root, v1)
            sys_fake.register_release('v1', v1)
            sys_fake.register_release('v2', v2)
            mgr = deploy.DeployManager(system=sys_fake, logger=lambda _: None)

            mgr.deploy(release='v2', poll_interval=0.5)
            (up,) = [e for e in sys_fake.events if e[0] == 'up']
            self.assertEqual(up[1], deploy.START_ORDER)
            self.assertEqual(sys_fake.hub_calls(), [])

            sys_fake.events.clear()
            mgr.rollback(poll_interval=0.5)
            self.assertEqual(sys_fake.hub_calls(), [])
            self.assertEqual(sys_fake.running['routes']['ref'], v1['routes']['ref'])

    def test_status_counts_the_routes_without_listing_their_exit_ips(self):
        v1 = _fake_release('v1', '1')
        with tempfile.TemporaryDirectory() as tmp:
            sys_fake = FakeDeploySystem(Path(tmp), v1)
            sys_fake.routes = [{'id': 'warp', 'service': 'warp', 'exit_ip': '203.0.113.7'},
                               {'id': 'tor-198-51-100-5', 'service': 'tor', 'exit_ip': '198.51.100.5'},
                               {'id': 'tor-198-51-100-6', 'service': 'tor', 'exit_ip': '198.51.100.6'}]
            st = deploy.DeployManager(system=sys_fake, logger=lambda _: None).status()
            # By provider, since each sends its own.
            self.assertEqual(st['routes'], {'status_code': 200, 'body': {
                'ready': True, 'routes': 3, 'providers': {'tor': 2, 'warp': 1}}})
            self.assertNotIn('203.0.113.7', json.dumps(st))

    def test_pull_failure_leaves_running_stack_and_state_untouched(self):
        v1 = _fake_release('v1', '1')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_fake = FakeDeploySystem(root, v1)
            sys_fake.pull_error = deploy.DeployError('registry unauthorized')
            mgr = deploy.DeployManager(system=sys_fake, logger=lambda _: None)
            initial_state = {
                'current': {'release': 'v1', 'deployed_at': '2026-12-01T00:00:00+00:00',
                            'images': deploy._strip_runtime_fields(v1)},
                'previous': None,
            }
            mgr.save_state(initial_state)

            with self.assertRaisesRegex(deploy.DeployError, 'registry unauthorized'):
                mgr.deploy(release='v2', poll_interval=0.1)

            self.assertEqual([e[0] for e in sys_fake.events], ['pull'])
            self.assertEqual(mgr.load_state(), initial_state)
            self.assertEqual(sys_fake.running['routes']['state'], 'running')

    def test_unhealthy_post_start_rolls_back_to_previous_immutable_images(self):
        v1 = _fake_release('v1', '1')
        v2 = _fake_release('v2', '2')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_fake = FakeDeploySystem(root, v1)
            sys_fake.register_release('v1', v1)
            sys_fake.register_release('v2', v2)
            sys_fake.sick_ref = v2['routes']['ref']
            mgr = deploy.DeployManager(system=sys_fake, logger=lambda _: None)
            initial_state = {
                'current': {'release': 'v1', 'deployed_at': '2026-12-01T00:00:00+00:00',
                            'images': deploy._strip_runtime_fields(v1)},
                'previous': None,
            }
            mgr.save_state(initial_state)

            with self.assertRaisesRegex(deploy.DeployError, 'rolled back to previous immutable images'):
                mgr.deploy(release='v2', health_timeout=1.0, poll_interval=0.5)

            for svc in deploy.SERVICES:
                self.assertEqual(sys_fake.running[svc]['ref'], v1[svc]['ref'])
                self.assertEqual(sys_fake.running[svc]['state'], 'running')
            self.assertEqual(mgr.load_state(), initial_state)

    def test_local_image_id_fallback_and_override_yaml(self):
        rec = deploy._image_record(
            configured_image='ghcr.io/example/routes:dev',
            image_id='sha256:' + 'c' * 64,
            repo_digest=None,
        )
        self.assertEqual(rec['ref'], 'sha256:' + 'c' * 64)
        yaml_text = deploy._format_override_yaml({'routes': rec['ref']})
        self.assertIn('services:', yaml_text)
        self.assertIn(f'image: "{rec["ref"]}"', yaml_text)

    def test_rollback_falls_back_to_local_image_id_when_repo_digest_missing_locally(self):
        v1 = _fake_release('local', '1')
        v2 = _fake_release('v2', '2')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_fake = FakeDeploySystem(root, v1)
            sys_fake.register_release('v2', v2)
            # Simulate a locally-built v1 image whose synthetic repo_digest is gone,
            # while its immutable image_id remains in the local Docker store.
            for svc in deploy.SERVICES:
                sys_fake.available_by_ref.pop(v1[svc]['ref'], None)
                sys_fake.available_by_ref[v1[svc]['image_id']] = dict(v1[svc])
            mgr = deploy.DeployManager(system=sys_fake, logger=lambda _: None)
            mgr.deploy(release='v2', poll_interval=0.1)
            sys_fake.events.clear()
            mgr.rollback(poll_interval=0.1)
            up_events = [e for e in sys_fake.events if e[0] == 'up']
            self.assertEqual([e[1] for e in up_events], [deploy.START_ORDER])
            for up in up_events:
                for svc in deploy.SERVICES:
                    self.assertEqual(up[2][svc], v1[svc]['image_id'])

    def test_a_provider_deploy_keeps_routes_and_the_other_providers_running(self):
        # The provider sends its list again: routes needs no restart.
        v1 = _fake_release('v1', '1')
        v2 = _fake_release('v2', '2')
        with tempfile.TemporaryDirectory() as tmp:
            sys_fake = FakeDeploySystem(Path(tmp), v1)
            sys_fake.register_release('v2', v2)
            mgr = deploy.DeployManager(system=sys_fake, logger=lambda _: None)
            res = mgr.deploy(release='v2', services=('psiphon',), poll_interval=0.1)
            self.assertIn(('pull', 'v2', ('psiphon',)), sys_fake.events)
            self.assertEqual(sys_fake.hub_calls(), [])
            self.assertEqual([e[1] for e in sys_fake.events if e[0] == 'up'], [('psiphon',)])
            # The record takes the new digest and keeps the others'.
            self.assertEqual(res['current']['images']['psiphon']['ref'], v2['psiphon']['ref'])
            for svc in set(deploy.SERVICES) - {'psiphon'}:
                self.assertEqual(res['current']['images'][svc]['ref'], v1[svc]['ref'])

    def test_a_first_deploy_starts_routes_before_the_providers_that_send_to_it(self):
        v1 = _fake_release('v1', '1')
        with tempfile.TemporaryDirectory() as tmp:
            sys_fake = FakeDeploySystem(Path(tmp), {})
            sys_fake.register_release('v1', v1)
            mgr = deploy.DeployManager(system=sys_fake, logger=lambda _: None)
            res = mgr.deploy(release='v1', poll_interval=0.1)
            self.assertEqual([e[1] for e in sys_fake.events if e[0] == 'up'], [deploy.START_ORDER])
            self.assertEqual(deploy.START_ORDER[0], 'routes')
            self.assertEqual(set(deploy.START_ORDER), set(deploy.SERVICES))
            self.assertIsNone(res['previous'])
            with self.assertRaisesRegex(deploy.DeployError, 'no previous release'):
                mgr.rollback(poll_interval=0.1)


class PartialDeployTests(unittest.TestCase):
    """``--only`` touches the selected services and no others: with ``--force``, when Compose
    fails halfway and in the automatic rollback (D-132)."""

    def setUp(self):
        self.v1 = _fake_release('v1', '1')
        self.v2 = _fake_release('v2', '2')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sys = FakeDeploySystem(Path(tmp.name), self.v1)
        self.sys.register_release('v1', self.v1)
        self.sys.register_release('v2', self.v2)
        self.mgr = deploy.DeployManager(system=self.sys, logger=lambda _: None)

    def deploy(self, *services, **options):
        return self.mgr.deploy(release='v2', services=services, health_timeout=1.0, poll_interval=0.5, **options)

    def assert_untouched(self, *selected):
        for svc in deploy.SERVICES:
            if svc not in selected:
                self.assertEqual(self.sys.running[svc], self.v1[svc], svc)
        self.assertEqual(self.sys.orphans, {'neighbour'})

    def test_force_recreates_the_selected_service_alone(self):
        self.sys.register_release('v2', self.v1)   # the same images under a new tag
        self.deploy('psiphon', force=True)
        self.assertEqual(self.sys.recreated, ['psiphon'])
        self.assert_untouched('psiphon')

    def test_force_on_the_whole_stack_recreates_every_service(self):
        self.sys.register_release('v2', self.v1)
        self.mgr.deploy(release='v2', force=True, poll_interval=0.1)
        self.assertEqual(set(self.sys.recreated), set(deploy.SERVICES))
        self.assertEqual(self.sys.orphans, set())

    def test_naming_every_service_still_leaves_other_containers_of_the_project(self):
        self.deploy(*deploy.SERVICES)
        self.assertEqual(self.sys.orphans, {'neighbour'})
        self.assertEqual(self.sys.running['routes']['ref'], self.v2['routes']['ref'])

    def test_a_stopped_service_outside_the_selection_stays_stopped(self):
        self.v1['tor'] = {**self.v1['tor'], 'state': 'exited'}
        self.sys.running['tor'] = dict(self.v1['tor'])
        self.deploy('opera')
        self.assertEqual(self.sys.recreated, ['opera'])
        self.assert_untouched('opera')

    def test_a_failed_provider_goes_back_alone(self):
        self.sys.up_fails_at = ('warp', self.v2['warp']['ref'])
        with self.assertRaisesRegex(deploy.DeployError, 'rolled back'):
            self.deploy('opera', 'warp')
        # opera was replaced before warp failed: both go back, nothing else moves.
        self.assertEqual(self.sys.recreated, ['opera', 'opera', 'warp'])
        for svc in ('opera', 'warp'):
            self.assertEqual((self.sys.running[svc]['ref'], self.sys.running[svc]['state']),
                             (self.v1[svc]['ref'], 'running'))
        self.assert_untouched('opera', 'warp')

    def test_a_service_compose_never_reached_is_not_replaced_by_the_rollback(self):
        self.sys.up_fails_at = ('opera', self.v2['opera']['ref'])
        with self.assertRaisesRegex(deploy.DeployError, 'rolled back'):
            self.deploy('opera', 'warp')
        self.assertEqual(self.sys.recreated, ['opera'])
        self.assert_untouched('opera')

    def test_a_failed_full_deploy_leaves_services_it_had_not_reached(self):
        self.sys.up_fails_at = ('opera', self.v2['opera']['ref'])
        with self.assertRaisesRegex(deploy.DeployError, 'rolled back'):
            self.mgr.deploy(release='v2', health_timeout=1.0, poll_interval=0.5)
        self.assertEqual(self.sys.running['tor'], self.v1['tor'])
        self.assertEqual({svc: self.sys.running[svc]['ref'] for svc in deploy.SERVICES},
                         {svc: self.v1[svc]['ref'] for svc in deploy.SERVICES})

    def test_no_service_depends_on_another_in_compose(self):
        # Compose would start or recreate a dependency along with a selected service.
        stack = yaml.safe_load((Path(deploy.__file__).resolve().parent / 'compose.yaml').read_text(encoding='utf-8'))
        self.assertEqual([name for name, service in stack['services'].items() if service.get('depends_on')], [])


class DeployCommandTests(unittest.TestCase):
    """The docker commands behind a deploy."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sys = deploy.DeploySystem(root=Path(tmp.name))
        self.calls = []
        self.sys._run = lambda command, env=None, check=True: (
            self.calls.append(command) or type('R', (), {'stdout': 'abc\n', 'returncode': 0})())

    def test_a_full_pull_names_the_release_images(self):
        self.sys.pull_release('v2')
        self.assertEqual(self.calls[-1][-len(deploy.SERVICES) - 1:], ['pull', *deploy.SERVICES])

    def test_orphans_go_and_containers_are_forced_only_when_asked(self):
        self.sys.up_services(['routes'], {}, release='v2', force_recreate=True, remove_orphans=True)
        command = self.calls[-1]
        self.assertEqual(command[command.index('up'):],
                         ['up', '-d', '--no-build', '--pull', 'never', '--remove-orphans', '--force-recreate',
                          'routes'])


class DeployCliTests(unittest.TestCase):
    """deploy.py stays the command line at the repository root, the stack's root (D-132); the
    deployment package does the work."""

    def test_the_stack_root_is_the_folder_of_deploy_py(self):
        # Compose takes .env and config/ from there, whatever the working directory (D-132).
        self.assertEqual(deploy.DeploySystem().root, Path(deploy.__file__).resolve().parent)

    def test_the_cli_runs_by_its_absolute_path_from_another_folder(self):
        # Deploys run it so from the production checkout: deployment/ must come from beside it.
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(Path(deploy.__file__).resolve()),
                                     '--help'], cwd=tmp, capture_output=True, text=True, encoding='utf-8',
                                    timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('{status,deploy,rollback}', result.stdout)

    def _main(self, argv, *, checkout, report=None):
        """deploy.main with the checkout at ``checkout`` and a stub manager; returns
        (exit code, the stub, stderr)."""
        real = deploy.DeploySystem
        with patch.object(deploy, 'DeploySystem', lambda **kw: real(root=checkout, **kw)), \
                patch.object(deploy, 'DeployManager') as manager, \
                patch('sys.stdout', new_callable=io.StringIO), \
                patch('sys.stderr', new_callable=io.StringIO) as err:
            manager.return_value.deploy.return_value = {'current': {'release': 'v2'}, 'previous': None}
            manager.return_value.status.return_value = report or {
                'recorded_current': None, 'recorded_previous': None, 'running': {}, 'mismatches': [],
                'routes': {'status_code': 200, 'body': {}}}
            code = deploy.main(argv)
        return code, manager, err.getvalue()

    def test_deploy_and_rollback_refuse_a_checkout_without_env(self):
        # A deploy once ran from a worktree with no .env: every service started without
        # keys and looked healthy. Now nothing starts.
        with tempfile.TemporaryDirectory() as tmp:
            for command in ('deploy', 'rollback'):
                with self.subTest(command=command):
                    code, manager, err = self._main([command], checkout=Path(tmp))
                    self.assertEqual(code, 2)
                    manager.assert_not_called()
                    self.assertIn('no .env', err)
            code, manager, _ = self._main(['status'], checkout=Path(tmp))
            self.assertEqual(code, 0)
            manager.assert_called_once()

    def test_allow_missing_env_runs_a_checkout_on_the_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, manager, _ = self._main(['deploy', '--allow-missing-env'], checkout=Path(tmp))
        self.assertEqual(code, 0)
        manager.return_value.deploy.assert_called_once()

    def test_a_private_folder_without_env_is_refused_for_every_command(self):
        # A wrong --private-dir: Compose would fail on its env file, and status would show an
        # empty stack as healthy. --allow-missing-env does not lift it.
        with tempfile.TemporaryDirectory() as tmp:
            checkout, private = Path(tmp) / 'checkout', Path(tmp) / 'private'
            checkout.mkdir()
            private.mkdir()
            (checkout / '.env').write_text('RELEASE=v1\n', encoding='utf-8')
            for argv in (['status'], ['deploy'], ['deploy', '--allow-missing-env'], ['rollback']):
                with self.subTest(argv=argv):
                    code, manager, err = self._main(['--private-dir', str(private), *argv], checkout=checkout)
                    self.assertEqual(code, 2)
                    manager.assert_not_called()
                    self.assertIn('no .env in the private folder', err)

    def test_a_missing_private_folder_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, manager, err = self._main(['--private-dir', str(Path(tmp) / 'absent'), 'status'],
                                            checkout=Path(tmp))
        self.assertEqual(code, 2)
        manager.assert_not_called()
        self.assertIn('does not exist', err)

    def test_a_private_folder_with_env_runs_and_warns_without_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout, private = Path(tmp) / 'checkout', Path(tmp) / 'private'
            checkout.mkdir()
            private.mkdir()
            (private / '.env').write_text('RELEASE=v1\n', encoding='utf-8')
            code, manager, err = self._main(['--private-dir', str(private), 'deploy'], checkout=checkout)
        self.assertEqual(code, 0)
        self.assertEqual(manager.call_args.args[0].private_dir, private.resolve())
        self.assertIn('no config/', err)


class PrivateFolderTests(unittest.TestCase):
    """The stack's private files may lie outside the checkout (D-132): Compose gets that
    .env and CONFIG_DIR, and the deploy's record and override go there too."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'checkout'
        self.private = Path(tmp.name) / 'private'
        self.root.mkdir()
        self.private.mkdir()
        self.calls = []

    def _system(self, **kwargs):
        system = deploy.DeploySystem(root=self.root, **kwargs)

        def run(command, env=None, check=True):
            self.calls.append((command, dict(env or {}), sorted(p.name for p in system.private_dir.iterdir())))
            return type('R', (), {'stdout': '', 'returncode': 0})()

        system._run = run
        return system

    def test_without_a_private_folder_compose_reads_the_checkout(self):
        self._system().pull_release('v2')
        command, env, _ = self.calls[-1]
        self.assertNotIn('--env-file', command)
        self.assertNotIn('CONFIG_DIR', env)

    def test_a_private_folder_gives_compose_its_env_file_and_config(self):
        self._system(private_dir=self.private).pull_release('v2')
        command, env, _ = self.calls[-1]
        self.assertEqual(command[:6], ['docker', 'compose', '-p', 'route-provider',
                                       '--env-file', str(self.private.resolve() / '.env')])
        self.assertEqual(env['CONFIG_DIR'], (self.private.resolve() / 'config').as_posix())
        self.assertEqual(env['RELEASE'], 'v2')

    def test_the_override_is_written_in_the_private_folder_and_removed(self):
        system = self._system(private_dir=self.private)
        system.up_services(['routes'], {'routes': 'img@sha256:' + 'a' * 64}, release='v2')
        command, _, private_files = self.calls[-1]
        self.assertIn(str(self.private.resolve() / deploy.OVERRIDE_FILENAME), command)
        self.assertEqual(private_files, [deploy.OVERRIDE_FILENAME])
        self.assertEqual(list(self.private.iterdir()), [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_the_settings_and_the_record_come_from_the_private_folder(self):
        (self.private / '.env').write_text('IMAGE_REGISTRY=registry.example/rg\nRELEASE=v7\n', encoding='utf-8')
        (self.root / '.env').write_text('IMAGE_REGISTRY=wrong.example\n', encoding='utf-8')
        # The shell's own values would win over both files.
        with patch.dict('os.environ'):
            for name in ('IMAGE_REGISTRY', 'RELEASE'):
                os.environ.pop(name, None)
            system = self._system(private_dir=self.private)
        self.assertEqual((system.registry, system.default_release), ('registry.example/rg', 'v7'))
        self.assertEqual(deploy.DeployManager(system).state_path, self.private.resolve() / deploy.STATE_FILENAME)

    def test_every_config_mount_follows_config_dir(self):
        compose = (Path(deploy.__file__).resolve().parent / 'compose.yaml').read_text(encoding='utf-8')
        mounts = [line.strip() for line in compose.splitlines() if ':/config' in line]
        self.assertEqual(len(mounts), 3)
        for line in mounts:
            self.assertEqual(line, '- ${CONFIG_DIR:-./config}:/config:ro')


class LiveRoutesIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_route_given_before_deploy_carries_bytes_after_deploy_and_rollback(self):
        """Real route provider HTTP API + proxy (D-154): a route given before
        the deploy carries bytes after it and after the rollback, through the same proxy URL.

        Nothing is drained or restored: the new provider lists the same route once its
        check sees the exit IP again, and until then answers that it does not list it."""
        target = '1.1.1.1'
        bytes_served = 0

        async def upstream(reader, writer):
            nonlocal bytes_served
            try:
                await headers(reader)
                writer.write(b'HTTP/1.1 200 OK\r\n\r\n')
                await writer.drain()
                await headers(reader)
                bytes_served += 1
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nalive')
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        with tempfile.TemporaryDirectory() as root_str:
            root = Path(root_str)
            async with await asyncio.start_server(upstream, '127.0.0.1', 0) as origin:
                origin_port = origin.sockets[0].getsockname()[1]

                def make_hub(*, checked):
                    fixture = {'id': 'fixture', 'upstream': f'http://127.0.0.1:{origin_port}'}
                    h = VPNHub({'providers': [fixture]}, root / 'hub')
                    h.providers['fixture'].healthy = checked
                    h.providers['fixture'].exit_ip = target if checked else None
                    return h

                replaced = []
                current_hub = [make_hub(checked=True)]

                async def dispatch_api(request):
                    return await current_hub[0].api(request)

                async def dispatch_proxy(reader, writer):
                    await current_hub[0].proxy(reader, writer)

                app = web.Application()
                app.router.add_route('*', '/{path:.*}', dispatch_api)
                async with TestServer(app) as api, await asyncio.start_server(dispatch_proxy, '127.0.0.1', 0) as proxy:
                    proxy_port = proxy.sockets[0].getsockname()[1]
                    current_hub[0].config['proxy_port'] = proxy_port
                    hub_url = str(api.make_url('/')).rstrip('/')

                    v1 = _fake_release('v1', '1')
                    v2 = _fake_release('v2', '2')
                    real_http = deploy.DeploySystem(root=root, hub_api=hub_url)

                    class HybridSystem(FakeDeploySystem):
                        def sleep(self, seconds):
                            real_http.sleep(seconds)

                        def monotonic(self):
                            return real_http.monotonic()

                        def http(self, method, url, payload=None, timeout=10.0):
                            if url.startswith(hub_url):
                                return real_http.http(method, url, payload=payload, timeout=timeout)
                            return super().http(method, url, payload=payload, timeout=timeout)

                        def up_services(self, services, pinned_images, *, release, **kwargs):
                            if 'routes' in services:
                                # Compose stops the old container (SIGTERM) and starts the new one.
                                current_hub[0].stop_event.set()
                                fresh = make_hub(checked=False)
                                fresh.config['proxy_port'] = proxy_port
                                current_hub[0] = fresh
                                replaced.append(release)
                            super().up_services(services, pinned_images, release=release, **kwargs)

                    hybrid = HybridSystem(root, v1)
                    hybrid.hub_api = hub_url
                    hybrid.register_release('v1', v1)
                    hybrid.register_release('v2', v2)
                    mgr = deploy.DeployManager(system=hybrid, logger=lambda _: None)

                    client = VPNHubClient(hub_url)

                    async def carries(path):
                        fresh = current_hub[0]
                        # Unchecked, the new provider does not list the route: it answers so.
                        self.assertIsNone(await asyncio.to_thread(client.route, route['id']))
                        await fresh.check(fresh.providers['fixture'])   # its exit IP again
                        self.assertEqual((await asyncio.to_thread(client.route, route['id']))['exit_ip'], target)
                        async with ClientSession(timeout=ClientTimeout(total=5)) as http:
                            async with http.get(f'http://{target}/{path}', proxy=route['proxy_url']) as resp:
                                self.assertEqual((resp.status, await resp.text()), (200, 'alive'))

                    with patch.object(hub_health, 'observe_ip', new=AsyncMock(return_value=target)):
                        route = await asyncio.to_thread(client.next, domains=[target])
                        self.assertEqual((route['id'], route['exit_ip']), ('fixture', target))

                        # --- Phase A: deploy; nothing waits for the route given before it ---
                        deploy_result = await asyncio.wait_for(asyncio.to_thread(
                            mgr.deploy, release='v2', pull=False, poll_interval=0.05), timeout=10)
                        self.assertEqual(replaced, ['v2'])
                        self.assertEqual(deploy_result['current']['images']['routes']['ref'], v2['routes']['ref'])
                        await carries('after-deploy')

                        # --- Phase B: rollback; the same proxy URL carries bytes once more ---
                        rb_result = await asyncio.wait_for(asyncio.to_thread(
                            mgr.rollback, poll_interval=0.05), timeout=10)
                        # The release before the first deploy was not recorded.
                        self.assertEqual(replaced, ['v2', 'unrecorded'])
                        self.assertEqual(rb_result['current']['images']['routes']['ref'], v1['routes']['ref'])
                        await carries('after-rollback')
                        self.assertEqual(bytes_served, 2)


if __name__ == '__main__':
    unittest.main()
