# Deploying the route provider

The stack runs on any x86-64 (amd64) host with Docker Engine 25 or later and Compose, a Linux
server or a desktop. `deploy.py` needs Python 3.11.

## 1. Prepare the host (once)

```bash
git clone https://github.com/bezvozni/route-provider.git
cd route-provider
cp .env.example .env
```

Compose reads `.env` and `config/` from the folder of `deploy.py`. Every setting has a working
default; the ones worth a look are `PSIPHON_COUNT` (about 45 MiB per client) and the host ports.
Private provider configs (Proton, WARP, known Opera exits) go into `config/`:
[config/README.md](config/README.md).

**Private files outside the checkout.** Keep a production checkout as plain code: put `.env`,
`config/` and `.deploy-state.json` into a folder of their own and name it on every run.

```bash
python -X utf8 -B deploy.py --private-dir /srv/route-provider.private deploy
```

Your own compose commands against such a stack need the same `--env-file <folder>/.env`, with
`CONFIG_DIR=<folder>/config` in it as an absolute path. Without `.env`, `deploy` and `rollback`
refuse with exit code 2 before anything is touched (`--allow-missing-env` runs on the defaults);
with `--private-dir` every command refuses a folder that has none.

**One stack per host.** `deploy.py` manages the compose project `route-provider`.

**Images.** `IMAGE_REGISTRY/<service>`. While the repository is private, so are its packages: log
in with a token that may read them (`docker login ghcr.io`), or build locally with `--build`.

## 2. First start and check

```bash
python -X utf8 -B deploy.py deploy --build       # or without --build, from the registry
curl -s http://127.0.0.1:18889/v1/routes         # the routes; ready once the first checks are done
python -X utf8 -B -m route_provider_client capacity   # per provider, no addresses
```

On its first start `opera` scans for exits (20 to 40 s) and keeps them in its volume.

## 3. Update and roll back

```bash
python -X utf8 -B deploy.py status [--json] [--strict]     # digests, drift from the record
python -X utf8 -B deploy.py deploy --release sha-<commit>
python -X utf8 -B deploy.py deploy --only opera            # opera and nothing else
python -X utf8 -B deploy.py deploy --only opera --force    # recreate it on the same image
python -X utf8 -B deploy.py rollback                       # the exact images before the last deploy
```

- Images are pulled or built and resolved to digests before anything stops. A failed pull leaves
  the stack as it was.
- `--only` touches the named services: with `--force`, when a start fails and in the automatic
  rollback. Containers `compose.yaml` does not name are removed only by a deploy without
  `--only` and by `rollback`.
- A failed start or an API that does not answer sends back the containers this deploy replaced,
  and no others. The record in `.deploy-state.json` changes only on success.
- `rollback` needs a recorded previous release; after a first deploy there is none.
- A provider whose program crashes after its container started does not fail a deploy: its
  routes go silent. Look at `capacity`.

**What clients notice.** While `routes` is replaced, open proxy connections close and the API is
away for some seconds. The routes come back with the same ids and exit IPs when the providers
send them again, within 15 s, and pass their checks. A provider's update takes its routes away
until it sends again.

## 4. Consumers on the same host

A consumer's compose project joins the provider's network:

```yaml
services:
  consumer:
    networks: [routes-net]
    environment:
      VPN_HUB_URL: http://routes:18889
      VPN_HUB_PROXY_PORT: "18888"
networks:
  routes-net:
    external: true
    name: ${ROUTES_NETWORK:-route-provider}
```

This stack creates the network, so it starts first. A consumer must not name a service of its
own `routes` on that network. `docker compose down` here fails to remove the network while a
consumer is on it, which is right.

## 5. State

Seven volumes, `<STATE_PREFIX>_<service>-state`: the exits Opera found, Psiphon's and Tor's data,
hide.me's list, and the last check results. `routes` writes state too, but takes no routes from
it: they come from the providers. Never run two stacks on the same volumes at once.

## 6. Switching from the stack inside request-gateway

The same services ran in the compose project `request-gateway`. The switch keeps their volumes
and ports, so host clients of `127.0.0.1:18888` and `18889` change nothing. Routes are away from
step 4 until step 5 is done, a few minutes; the gateway answers that it has none.

**Before.** None of this touches the running stack.

1. Choose the releases: a `sha-<commit>` of this repository and, for request-gateway,
   **`e41e7f3`** (`sha-e41e7f3`): it takes routes from outside and still runs `pinggy` itself. Not
   its `main`: from `8206caa` on, `pinggy` is a stack of its own, and that is a separate switch,
   described in request-gateway's `DEPLOY.md`. Have both images on the host: `deploy.py --private-dir <new> deploy`
   is step 4, so here only pull or build
   (`docker compose -p route-provider --env-file <new>/.env build` or `pull`).
2. Make the private folder `<new>`: `config/` copied from the old one, and an `.env` with the
   provider settings of the old `.env` (`OPERA_*`, `PSIPHON_*`, `HIDE_ME_*`, `PROTON_*`,
   `WARP_*`, `TOR_*`, `BIND_IP`, `HUB_*_PORT`, `OTEL_*`), plus:

   ```
   STATE_PREFIX=request-gateway
   ROUTES_NETWORK=route-provider
   ```

   `docker volume ls` must list `request-gateway_route-state` and the six others under that
   prefix. Copy the old `.deploy-state.json` aside and note the running commit of the old
   checkout: `deploy.py status` there.
3. Write down `capacity` of the running stack, to compare with later.

**Switch.**

4. Stop the old services, without removing them, and start this stack:

   ```bash
   docker compose -p request-gateway stop routes opera psiphon hide-me proton warp tor
   python -X utf8 -B deploy.py --private-dir <new> deploy --release sha-<commit>
   python -X utf8 -B -m route_provider_client capacity
   ```

   Compose warns that the volumes were created for another project. That is expected, and it
   uses them as they are.
5. Deploy request-gateway from a checkout at `e41e7f3`, `gateway` and `pinggy` only
   (`deploy --release sha-e41e7f3 --only gateway pinggy`): the stopped containers stay for a rollback.
6. Check: `/v1/health` of the gateway, one page through it, `capacity` against step 3.

**Roll back** at any point:

```bash
docker compose -p route-provider stop
docker compose -p request-gateway start routes opera psiphon hide-me proton warp tor
```

and, if step 5 was done, deploy request-gateway at its old commit from its old checkout
(`--only gateway pinggy`). The volumes are the same, so nothing is copied back.

Do not use `deploy.py rollback` of the new checkout for this: it removes the stopped containers.

**After** a few quiet days, `deploy.py deploy --force` of request-gateway at the same `e41e7f3`,
without `--only`, removes the seven stopped containers; their volumes stay. From then on a rollback is
`docker compose -p route-provider stop` and a full deploy of the old request-gateway commit from its
old checkout.

These steps were rehearsed on 2026-12-31 on the real images of both sides, with a stub provider in
place of the VPNs: forward, back, forward again, and back once the old containers were gone. Not
rehearsed: real VPN clients on the old volumes, and Tor.
