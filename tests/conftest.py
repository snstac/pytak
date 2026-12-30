"""Offline doubles for tests of IPv4 socket setup, not datagram I/O."""

import errno
import socket
from unittest import mock

import pytest

from pytak import asyncio_dgram, client_functions as cf


@pytest.fixture
def udp_sockets(request, monkeypatch):
    """Model bind ordering only in offline mode; never relax pytest-socket."""
    if not request.config.getoption("--disable-socket", default=False):
        return

    bound = {}

    class Datagram:
        def __init__(self, family, kind):
            assert (family, kind) == (socket.AF_INET, socket.SOCK_DGRAM)
            self.options = {}
            self.closed = False
            self.address = ("0.0.0.0", 0)

        def setsockopt(self, level, option, value):
            self.options[level, option] = value

        def getsockopt(self, level, option):
            return self.options.get((level, option), 0)

        def bind(self, address):
            host, port = address
            if host.startswith("192.0.2."):
                raise OSError(errno.EADDRNOTAVAIL, host)
            reuse = self.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)
            if port in bound and not (bound[port] and reuse):
                raise OSError(errno.EADDRINUSE, host)
            port = port or 50000 + len(bound)
            bound[port] = reuse
            self.address = (host, port)

        def connect(self, address):
            self.address = ("127.0.0.1", 0)

        def getsockname(self):
            return self.address

        def close(self):
            self.closed = True

        def fileno(self):
            return -1 if self.closed else 1

    class LocalSocketModule:
        socket = Datagram

        def __getattr__(self, name):
            return getattr(socket, name)

    async def from_socket(sock):
        reader = mock.Mock(spec=asyncio_dgram.DatagramServer)
        reader.socket = sock
        reader.close.side_effect = sock.close
        return reader

    async def connect(remote, **kwargs):
        writer = mock.Mock(spec=asyncio_dgram.DatagramClient)
        writer.socket = Datagram(socket.AF_INET, socket.SOCK_DGRAM)
        return writer

    # Limit doubles to PyTAK's UDP factory. Other code, including DNS and
    # asyncio, remains subject to the actual process-wide socket guard.
    monkeypatch.setattr(cf, "socket", LocalSocketModule())
    monkeypatch.setattr(cf, "from_socket", from_socket)
    monkeypatch.setattr(cf, "dgconnect", connect)
