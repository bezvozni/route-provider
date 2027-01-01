# Psiphon routes for VPN Hub: independent console tunnel-core clients.
# Build from the repository root (compose does): -f route_provider/providers/psiphon/Dockerfile .
# Same pinned Python 3.11 base as the other images (docker/python-base.index.json).
FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app GOGC=30
WORKDIR /app
# The route provider's package: the provider runtime and this provider's folder.
ARG RP=route_provider

# Psiphon comes from a fixed upstream commit: its master branch replaces the file
# and the checksum then fails. To update, change the commit and sha256 together.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL --retry 5 --retry-all-errors --retry-delay 3 -o /usr/local/bin/psiphon \
        https://raw.githubusercontent.com/Psiphon-Labs/psiphon-tunnel-core-binaries/3ec398d5710527bb7a01684aecf413c74ce81eed/linux/psiphon-tunnel-core-x86_64 \
    && echo "151d70ee3a96d0a1336794fdd5ef5fa8da096577019bf540d488b2caa252efa9  /usr/local/bin/psiphon" | sha256sum -c - \
    && mkdir -p /usr/share/doc/route-provider \
    && curl -fsSL --retry 5 --retry-all-errors --retry-delay 3 -o /usr/share/doc/route-provider/psiphon-source.tar.gz \
        https://codeload.github.com/Psiphon-Labs/psiphon-tunnel-core/tar.gz/97c7eb11de4e7f5ebb3cfe7ee4c823764ca6aa21 \
    && echo "c4a81a3cef8fb6b2325c53f7ddaa49c5e4cafcfaf6d43f69b23a1b98a487ec42  /usr/share/doc/route-provider/psiphon-source.tar.gz" | sha256sum -c - \
    && chmod 755 /usr/local/bin/psiphon \
    && useradd --system --uid 10002 --create-home tunnel \
    && mkdir -p /run/providers /var/lib/provider $RP/providers/psiphon \
    && chown tunnel /run/providers /var/lib/provider \
    && touch $RP/__init__.py $RP/providers/__init__.py $RP/providers/psiphon/__init__.py

COPY ${RP}/providers/supervisor.py ${RP}/providers/finding.py ${RP}/providers/
# The helpers and the client package the code above imports.
COPY route_provider/shared/*.py route_provider/shared/
COPY route_provider_client/*.py route_provider_client/
COPY ${RP}/providers/psiphon/container.py ${RP}/providers/psiphon/regions.py ${RP}/providers/psiphon/config.json \
     ${RP}/providers/psiphon/

# D-158: notices accompany the downloaded executable in the distributed image.
COPY third_party/* /usr/share/doc/route-provider/

USER tunnel
STOPSIGNAL SIGTERM
CMD ["python", "-X", "utf8", "-B", "-m", "route_provider.providers.psiphon.container"]
