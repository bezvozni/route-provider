"""What a deploy does to the containers of the real compose.yaml, with stub images.

    python tests/container/deploy_smoke.py

The unit tests replace Docker with a fake; this script runs ``deployment`` against Docker
Compose itself, since the harm a partial deploy did came from Compose: it recreates a
dependency whose environment names the release and removes containers it does not know.
Every service runs one small image that answers its health check. The stack has its own
project name, ports, volumes and private folder, and everything is removed at the end. No
provider, route, key or site is involved.

It checks by container id which services a deploy replaced: a partial deploy, ``--force``,
a start that fails halfway with its automatic rollback, a routes that never answers, every
service by name, a full deploy and a rollback. It also checks the switch from the stack that ran these services
before (DEPLOY.md): with STATE_PREFIX the volumes of that stack are used, and a client in
another project reaches routes by name over ROUTES_NETWORK.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from deployment import DeployError  # noqa: E402
from deployment.images import SERVICES  # noqa: E402
from deployment.manager import DeployManager  # noqa: E402
from deployment.system import DeploySystem  # noqa: E402

BASE = 'python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1'
PORTS = {'HUB_PROXY_PORT': 28888, 'HUB_API_PORT': 28889}
LISTEN = {'routes': 18889}
STUB = '''
import http.server, json, pathlib, signal, sys
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
port, healthy = int(sys.argv[1]), sys.argv[2] == '1'
if not port:
    pathlib.Path('/tmp/provider.ready').touch()
    signal.pause()
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if healthy else 503)
        self.end_headers()
        self.wfile.write(json.dumps({'ready': True, 'routes': []}).encode())
    def log_message(self, *_):
        pass
http.server.ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
'''


def docker(*args, check=True, text=None):
    done = subprocess.run(['docker', *args], input=text, capture_output=True, text=True, encoding='utf-8', check=False)
    if check and done.returncode:
        raise RuntimeError(f'docker {" ".join(args[:3])}: {done.stderr[-800:]}')
    return done.stdout.strip()


def build(registry, service, tag, *, healthy=True, starts=True):
    """A stub of ``service``. compose.yaml's own command for routes runs
    ``opentelemetry-instrument``, so the stub stands in for that program."""
    run = f'exec python /stub.py {LISTEN.get(service, 0)} {int(healthy)}'
    # Docker refuses to start a container whose user is not in its image. A missing program
    # would not do: init runs it, and Compose reports a started container.
    user = '' if starts else 'USER missing\n'
    dockerfile = (f'FROM {BASE}\nLABEL release={tag}\n'
                  f'RUN printf %s {STUB.encode().hex()} | python -c '
                  '"import sys; open(\'/stub.py\', \'wb\').write(bytes.fromhex(sys.stdin.read()))"\n'
                  f'RUN printf \'#!/bin/sh\\n{run}\\n\' > /stub.sh && chmod 755 /stub.sh\n'
                  f'ENTRYPOINT ["/stub.sh"]\n{user}')
    docker('build', '-q', '-t', f'{registry}/{service}:{tag}', '-', text=dockerfile)


class Stack:
    def __init__(self, private):
        self.name = f'rp-deploy-smoke-{uuid.uuid4().hex[:8]}'
        self.registry = f'{self.name}.invalid'
        (private / 'config').mkdir()
        settings = {**PORTS, 'IMAGE_REGISTRY': self.registry,
                    'ROUTES_NETWORK': f'{self.name}-net', 'STATE_PREFIX': f'{self.name}-old',
                    'OTEL_SDK_DISABLED': 'true'}
        (private / '.env').write_text(''.join(f'{k}={v}\n' for k, v in settings.items()), encoding='utf-8')
        self.system = DeploySystem(project=self.name, private_dir=private)
        self.manager = DeployManager(self.system, logger=lambda line: print('   ', line, flush=True))

    def images(self):
        jobs = [(service, tag, {}) for service in SERVICES for tag in ('v1', 'v2')]
        jobs += [('routes', 'sick', {'healthy': False}), ('psiphon', 'broken', {}),
                 ('warp', 'broken', {'starts': False})]
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda job: build(self.registry, job[0], job[1], **job[2]), jobs))

    def old_state(self):
        """The routes volume as the stack inside request-gateway left it: made by Compose for
        another project, with something in it. Returns its name."""
        old = f'{self.name}-old'
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'compose.yaml'
            file.write_text(f'''services:
  routes:
    image: {self.registry}/routes:v1
    entrypoint: ["sh", "-c", "echo old > /state/kept"]
    volumes: ["route-state:/state"]
volumes:
  route-state:
''', encoding='utf-8')
            docker('compose', '-p', old, '-f', str(file), 'run', '--rm', 'routes')
        docker('network', 'rm', f'{old}_default', check=False)
        return f'{old}_route-state'

    def deploy(self, release, *services, timeout=60.0, **options):
        return self.manager.deploy(release=release, services=services or None, pull=False,
                                   health_timeout=timeout, **options)

    def containers(self):
        return {service: info['container_id'] for service, info in self.system.inspect_running().items()}

    def release_of(self, service):
        return self.system.inspect_running()[service]['configured_image'], docker(
            'inspect', '-f', '{{index .Config.Labels "release"}}', self.containers()[service])

    def expect(self, name, replaced, action, error=None):
        print(f'{name}...', flush=True)
        before = self.containers()
        try:
            action()
        except DeployError as raised:
            if error is None or error not in str(raised):
                raise
        else:
            assert error is None, f'{name}: no DeployError'
        after = self.containers()
        moved = {service for service in SERVICES if before[service] != after[service]}
        assert moved == set(replaced), f'{name}: replaced {sorted(moved)}, expected {sorted(replaced)}'
        states = {service: info['state'] for service, info in self.system.inspect_running().items()}
        assert set(states.values()) == {'running'}, f'{name}: {states}'

    def remove(self):
        self.system.compose('down', '-v', '--remove-orphans', '-t', '2', check=False)
        docker('rm', '-f', f'{self.name}-neighbour', check=False)
        # Compose leaves the old stack's volume alone, even on ``down -v``.
        docker('volume', 'rm', '-f', f'{self.name}-old_route-state', check=False)
        images = docker('images', '-q', '--filter', f'reference={self.registry}/*').split()
        if images:
            docker('rmi', '-f', *set(images), check=False)


def main():
    with tempfile.TemporaryDirectory() as folder:
        stack = Stack(Path(folder))
        neighbour = f'{stack.name}-neighbour'
        try:
            print('stub images...', flush=True)
            stack.images()
            old_volume = stack.old_state()
            stack.expect('first start', SERVICES, lambda: stack.deploy('v1'))
            mounts = docker('inspect', '-f', '{{range .Mounts}}{{.Name}} {{end}}', stack.containers()['routes'])
            assert old_volume in mounts.split(), f'routes does not use the volume of the old stack: {mounts}'
            kept = docker('exec', stack.containers()['routes'], 'cat', '/var/lib/routes/state/kept')
            assert kept == 'old', 'the state of the old stack is gone'
            probe = "import urllib.request; urllib.request.urlopen('http://routes:18889/v1/routes', timeout=5)"
            docker('run', '--rm', '--network', f'{stack.name}-net', '--entrypoint', 'python',
                   f'{stack.registry}/opera:v1', '-c', probe)
            # A container of the same project that compose.yaml does not name.
            docker('run', '-d', '--name', neighbour, '--label', f'com.docker.compose.project={stack.name}',
                   '--label', 'com.docker.compose.service=neighbour', '--label', 'com.docker.compose.oneoff=False',
                   '--label', 'com.docker.compose.config-hash=0',
                   f'{stack.registry}/opera:v1')

            def neighbour_runs():
                return docker('inspect', '-f', '{{.State.Running}}', neighbour, check=False) == 'true'

            stack.expect('only opera', {'opera'}, lambda: stack.deploy('v2', 'opera'))
            stack.expect('only opera, forced', {'opera'}, lambda: stack.deploy('v2', 'opera', force=True))
            stack.expect('nothing to do', (), lambda: stack.deploy('v2', 'opera'))
            # warp cannot start; psiphon may have been replaced by then, and goes back.
            before = stack.manager.load_state()
            print('a start that fails halfway...', flush=True)
            others = {s: c for s, c in stack.containers().items() if s not in ('psiphon', 'warp')}
            try:
                stack.deploy('broken', 'psiphon', 'warp')
            except DeployError as error:
                assert 'rolled back' in str(error), error
            else:
                raise AssertionError('a broken warp was deployed')
            after = stack.containers()
            assert {s: after[s] for s in others} == others, 'the rollback reached other services'
            for service in ('psiphon', 'warp'):
                assert stack.release_of(service)[1] == 'v1', f'{service} did not go back'
            assert stack.manager.load_state() == before, 'a failed deploy changed the record'
            stack.expect('a routes that never answers', {'routes'}, lambda: stack.deploy('sick', 'routes', timeout=5.0),
                         error='rolled back')
            assert stack.release_of('routes')[1] == 'v1', 'routes did not go back'
            stack.expect('every service by name', {'opera'}, lambda: stack.deploy('v1', *SERVICES))
            assert neighbour_runs(), 'a partial deploy removed a container it does not know'
            stack.expect('opera again', {'opera'}, lambda: stack.deploy('v2', 'opera'))
            stack.expect('the rest of the stack', set(SERVICES) - {'opera'}, lambda: stack.deploy('v2'))
            assert not neighbour_runs(), 'a full deploy left an orphan'
            stack.expect('rollback', set(SERVICES) - {'opera'},
                         lambda: stack.manager.rollback(health_timeout=60.0))
        finally:
            stack.remove()
    print('deploy smoke ok')


if __name__ == '__main__':
    main()
