"""Bidirectional socket relay for the egress proxy."""

from __future__ import annotations

import contextlib
import re
import select
import socket


def _relay(
    client: socket.socket,
    upstream: socket.socket,
    idle_timeout: float,
    capture_status: bool = False,
):
    """Relay bytes bidirectionally.

    Returns (client_to_upstream, upstream_to_client, status).
    """
    bytes_in = 0
    bytes_out = 0
    status = None
    first = b""
    client_open = True
    upstream_open = True
    while client_open or upstream_open:
        readers = []
        if client_open:
            readers.append(client)
        if upstream_open:
            readers.append(upstream)
        if not readers:
            break
        try:
            ready, _, _ = select.select(readers, [], [], idle_timeout)
        except (OSError, ValueError):
            break
        if not ready:
            break
        for sock in ready:
            try:
                data = sock.recv(65536)
            except (TimeoutError, OSError):
                data = b""
            if sock is client:
                if not data:
                    client_open = False
                    with contextlib.suppress(OSError):
                        upstream.shutdown(socket.SHUT_WR)
                    continue
                try:
                    upstream.sendall(data)
                except OSError:
                    return bytes_in, bytes_out, status
                bytes_in += len(data)
            else:
                if not data:
                    return bytes_in, bytes_out, status
                try:
                    client.sendall(data)
                except OSError:
                    return bytes_in, bytes_out, status
                bytes_out += len(data)
                if capture_status and status is None:
                    first += data
                    if len(first) > 16:
                        match = re.match(rb"HTTP/\d\.\d\s+(\d{3})", first)
                        if match:
                            status = int(match.group(1))
    return bytes_in, bytes_out, status
