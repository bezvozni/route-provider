"""SIGTERM on the event loop: a service stops cleanly when Docker stops its container.

Windows has no such signal on the loop.
"""
import asyncio
import os


def on_sigterm(callback):
    """Call ``callback`` on SIGTERM, where the running loop can (not on Windows)."""
    if os.name != 'nt':
        import signal
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, callback)
