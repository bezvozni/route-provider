"""Helpers the Hub, the providers and Tor share.

``shared`` imports no other package of the route provider. Each image that runs code
importing it copies its modules.

- ``http_proxy``: an HTTP proxy request (head, Basic credentials, destination) and the
  refusal, with the realm clients may rely on.
- ``http_json``: the API's error answer.
- ``env``: settings from environment variables, and ports.
- ``jsonlog``: one JSON object per line on stdout.
- ``files``: an atomic write and a non-blocking OS file lock.
- ``aio``: SIGTERM.
"""
