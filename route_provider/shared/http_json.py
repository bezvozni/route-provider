"""The API's error answer: ``{"error": code}``; a 503 also says ``Retry-After: 5``.

A client reads the code from the body. aiohttp is imported only here in ``shared``: a
provider image without it uses the other helpers.
"""


def error_response(code, status):
    """An API's error answer: ``{"error": code}``; a 503 asks to retry in 5 s."""
    from aiohttp import web
    headers = {'Retry-After': '5'} if status == 503 else None
    return web.json_response({'error': code}, status=status, headers=headers)
