#!/usr/bin/env python3
"""
allow_proxy.py - a local CONNECT proxy for the helper's sandbox.

sandbox-exec cannot filter network traffic by host name, so the sandbox only allows
connections to this proxy's port, and the proxy decides what gets through.

Usage: allow_proxy.py <port> hosts <host1,host2,...>
       allow_proxy.py <port> public
  hosts   only these exact host names (the adapter's API hosts)
  public  any public address; local and private addresses are refused. For research
          tasks whose workspace holds public information only.

Only CONNECT to port 443 is let through. In public mode the proxy connects to the address it
checked, so a name that resolves to a public address once and a local one the next time cannot
reach local services. Known gap: with fake-ip DNS (see FAKE_IP_RANGES) every name gets a fake
public address, so a name that really points at a local machine is not refused.
The proxy exits when the process that started it is gone.
"""

import asyncio
import ipaddress
import os
import socket
import sys

PORT = 443

# Proxy tools that use "fake-ip" DNS (Clash, mihomo and similar) answer every public
# name with an address from these ranges. They stand for public hosts, not local ones.
FAKE_IP_RANGES = [ipaddress.ip_network("198.18.0.0/15"),
                  ipaddress.ip_network("fdfe:dcba:9876::/48")]


def address_is_public(address):
    ip = ipaddress.ip_address(address)
    if any(ip.version == r.version and ip in r for r in FAKE_IP_RANGES):
        return True
    return ip.is_global


def target(host, mode, hosts=(), resolve=None):
    """Where to connect for host: the host name itself (hosts mode), a checked public address
    (public mode), or None when refused."""
    if mode == "hosts":
        return host if host in hosts else None
    if not host or host == "localhost" or host.endswith(".local"):
        return None
    try:
        addresses = [info[4][0] for info in (resolve or socket.getaddrinfo)(host, PORT)]
    except OSError:
        return None
    if not addresses or not all(address_is_public(a) for a in addresses):
        return None
    return addresses[0]


def allowed(host, mode, hosts=(), resolve=None):
    return target(host, mode, hosts, resolve) is not None


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


def make_handler(mode, hosts):
    async def handle(reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            parts = head.split(b"\r\n")[0].decode("latin1").split()
            method, where = (parts + ["", ""])[:2]
            host, _, port = where.rpartition(":")
            connect_to = (target(host, mode, hosts) if method == "CONNECT" and port == str(PORT)
                          else None)
            if connect_to is None:
                print("DENY", method, where, flush=True)
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                writer.close()
                return
            print("ALLOW", host, flush=True)
            up_reader, up_writer = await asyncio.open_connection(connect_to, PORT)
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as e:
            print("ERROR", type(e).__name__, flush=True)
            writer.close()
    return handle


async def exit_with_parent(parent):
    """dispatch.py stops the proxy when a run ends; if dispatch.py is killed instead, stop anyway,
    so a helper left running loses its network and cannot keep spending. A parent of 1 means the
    parent was already gone when the proxy started (an orphan is handed to launchd or init)."""
    while parent != 1 and os.getppid() == parent:
        await asyncio.sleep(1)
    os._exit(0)


async def serve(port, mode, hosts):
    server = await asyncio.start_server(make_handler(mode, hosts), "127.0.0.1", port)
    watcher = asyncio.create_task(exit_with_parent(os.getppid()))
    async with server:
        await server.serve_forever()
    watcher.cancel()


def parse_args(argv):
    port, mode = int(argv[0]), argv[1]
    if mode == "hosts":
        hosts = frozenset(h for h in argv[2].split(",") if h)
        if not hosts:
            raise SystemExit("hosts mode needs at least one host")
        return port, mode, hosts
    if mode == "public":
        return port, mode, frozenset()
    raise SystemExit(f"unknown mode: {mode}")


if __name__ == "__main__":
    asyncio.run(serve(*parse_args(sys.argv[1:])))
