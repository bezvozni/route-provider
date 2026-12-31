"""JSON over HTTP to the route provider's API.

The client and the providers' pushes (``route_provider/providers/supervisor.py``) use it.
Calls go straight to the service: proxy variables in the environment are ignored. An
error answer is ``{"error": code}``; a 503 also says ``Retry-After: 5``.

Each call is a CLIENT span that hands its trace on in ``traceparent``, so the called
service's spans join the caller's trace (D-156). The span names the endpoint's
``template`` and the server's address, never the URL: a path may carry a
route id. OpenTelemetry is optional: without it a call is not traced.
"""
import json
import urllib.error
import urllib.request
from urllib.parse import urlsplit

try:
    from opentelemetry import propagate
    from opentelemetry import trace
    from opentelemetry.trace import SpanKind
except ImportError:
    trace = None

_TRACER = trace.get_tracer(__name__) if trace is not None else None


def opener():
    """A urllib opener that ignores the environment's proxy variables."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(opener, method, url, payload=None, *, timeout, template=None):
    """Send ``payload`` as JSON (none: no body) and read the JSON answer.

    ``template``: the endpoint as its API names it, ``/v1/routes/{id}`` for a path with
    an id; it names the span. An error status raises ``urllib.error.HTTPError``,
    whose body holds the code."""
    data = None if payload is None else json.dumps(payload).encode()
    headers = {'Content-Type': 'application/json'}
    if _TRACER is None:
        return _send(opener, method, url, data, headers, timeout)[0]
    parts = urlsplit(url)
    attributes = {'http.request.method': method, 'server.address': parts.hostname or '',
                  'server.port': parts.port or (443 if parts.scheme == 'https' else 80)}
    if template:
        attributes['url.template'] = template
    name = f'{method} {template}' if template else method
    with _TRACER.start_as_current_span(name, kind=SpanKind.CLIENT, attributes=attributes) as span:
        propagate.inject(headers)
        try:
            answer, status = _send(opener, method, url, data, headers, timeout)
        except urllib.error.HTTPError as error:
            span.set_attributes({'http.response.status_code': error.code, 'error.type': str(error.code)})
            raise
        except OSError as error:
            span.set_attribute('error.type', type(error).__name__)
            raise
        if isinstance(status, int):
            span.set_attribute('http.response.status_code', status)
        return answer


def _send(opener, method, url, data, headers, timeout):
    """The JSON answer and its status."""
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    with opener.open(request, timeout=timeout) as response:
        return json.load(response), getattr(response, 'status', None)
