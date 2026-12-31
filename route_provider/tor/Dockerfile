# Tor as an ordinary provider of the route provider: the tor client and its adapter
# (circuits.py), which keeps a stock of circuits and sends them as routes. Tor is a client
# only here (D-124): it never relays or exits traffic.
# Build from the repository root (compose does): -f route_provider/tor/Dockerfile .
# Same pinned Python 3.11 base as the other images (docker/python-base.index.json).
FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app STATE_DIR=/tmp/provider
WORKDIR /app
# The route provider's package: the provider runtime Tor shares with the VPN providers.
ARG RP=route_provider
ARG TOR=route_provider/tor

RUN apt-get update && apt-get install -y --no-install-recommends tor ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /var/lib/tor $RP/providers $TOR \
    && chown -R debian-tor:debian-tor /var/lib/tor \
    && chmod 700 /var/lib/tor \
    && touch $RP/__init__.py $RP/providers/__init__.py

COPY ${RP}/network.py ${RP}/
COPY ${RP}/providers/supervisor.py ${RP}/providers/
# The helpers and the client package the code above imports.
COPY route_provider/shared/*.py route_provider/shared/
COPY route_provider_client/*.py route_provider_client/
COPY ${TOR}/__init__.py ${TOR}/circuits.py ${TOR}/container.py ${TOR}/
COPY ${TOR}/container.torrc /etc/tor/torrc
USER debian-tor
EXPOSE 19051
STOPSIGNAL SIGTERM
CMD ["python", "-X", "utf8", "-B", "-m", "route_provider.tor.container"]
