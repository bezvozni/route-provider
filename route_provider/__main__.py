"""The route provider: one API and one proxy for the routes every provider sends.

``python -m route_provider --config <file>`` runs the Hub with the
route provider's sources and its choice among them (``route_provider_client/sources.py``).
"""
from route_provider.vpn_hub.server import main
from route_provider_client.sources import SOURCES, source_order

main(sources=SOURCES, source_order=source_order)
