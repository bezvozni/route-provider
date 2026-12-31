# hide.me routes for VPN Hub: our adapter of the extension API, one process per location.
# Build from the repository root (compose does): -f route_provider/providers/hide_me/Dockerfile .
# Same pinned Python 3.11 base as the other images (docker/python-base.index.json).
FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app
WORKDIR /app
# The route provider's package: the provider runtime and this provider's folder.
ARG RP=route_provider

COPY ci/requirements-routes.txt /tmp/requirements-routes.txt
RUN python -m pip install --no-cache-dir -r /tmp/requirements-routes.txt \
    && rm -f /tmp/requirements-routes.txt \
    && useradd --system --uid 10002 --create-home tunnel \
    && mkdir -p /run/providers /var/lib/provider $RP/providers/hide_me \
    && chown tunnel /run/providers /var/lib/provider \
    && touch $RP/__init__.py $RP/providers/__init__.py $RP/providers/hide_me/__init__.py

COPY ${RP}/network.py ${RP}/
COPY ${RP}/providers/supervisor.py ${RP}/providers/finding.py ${RP}/providers/
# The helpers and the client package the code above imports.
COPY route_provider/shared/*.py route_provider/shared/
COPY route_provider_client/*.py route_provider_client/
COPY ${RP}/providers/hide_me/container.py ${RP}/providers/hide_me/adapter.py ${RP}/providers/hide_me/locations.py \
     ${RP}/providers/hide_me/

USER tunnel
STOPSIGNAL SIGTERM
CMD ["python", "-X", "utf8", "-B", "-m", "route_provider.providers.hide_me.container"]
