"""Offline test boundary."""

import ipaddress
import os
import socket
import subprocess
import tempfile

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_connect = socket.socket.connect


def guarded(sock, address):
    if isinstance(address, tuple) and address[0] != "localhost":
        try:
            if ipaddress.ip_address(address[0]).is_loopback:
                return _connect(sock, address)
        except ValueError:
            pass
        raise AssertionError("external connection")
    return _connect(sock, address)


socket.socket.connect = guarded

# The index stores resolved paths, and some tests call its internals directly.
# The system's temporary folder can be a Windows short name or, on macOS, a link.
tempfile.tempdir = os.path.realpath(tempfile.gettempdir())
