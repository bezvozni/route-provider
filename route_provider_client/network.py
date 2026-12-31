"""What a proxy in front of a route needs: a head, the destination check and the relay.

A route is an HTTP proxy at the route provider. A service that puts its own proxy in front
of it, such as an entry with its own credentials, reads a request's head, refuses a
destination that is not public, and relays bytes with these. The route provider's own proxy
and the providers use the same code, so there is one check of destinations.
"""
import asyncio
import ipaddress
import socket

from route_provider_client.domains import under_any

HEADERS_SECONDS = 20   # an answer's head, the CONNECT answer of an upstream proxy included


async def headers(reader):
    return await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), HEADERS_SECONDS)


async def close(writer):
    if writer is not None:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), 2)
        except (OSError, asyncio.TimeoutError):
            pass


async def public_destination(host, port, allowed=()):
    """Raise ``ValueError('denied_destination')`` unless ``host`` may be reached: port 80 or
    443, under one of the ``allowed`` domains when any are named, and every address it
    resolves to is a public one."""
    host = host.rstrip('.').lower()
    if not host or port not in (80, 443):
        raise ValueError('denied_destination')
    if allowed and not under_any(host, allowed):
        raise ValueError('denied_destination')
    addresses = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM), 10)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError('denied_destination')


async def pipe(reader, writer, counter=None, key=None):
    while data := await reader.read(65536):
        if counter is not None:
            counter[key] = counter.get(key, 0) + len(data)
        writer.write(data)
        await writer.drain()


async def relay(client_reader, client_writer, remote_reader, remote_writer, counter=None):
    # counter, when given, accumulates client payload bytes as 'up'/'down'.
    tasks = [asyncio.create_task(pipe(client_reader, remote_writer, counter, 'up')),
             asyncio.create_task(pipe(remote_reader, client_writer, counter, 'down'))]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
