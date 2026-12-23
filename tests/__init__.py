"""Offline test boundary."""

import ipaddress
import socket
import subprocess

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
