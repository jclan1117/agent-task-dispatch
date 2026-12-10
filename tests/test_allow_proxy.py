"""allow_proxy: arguments, what each mode lets through, where it connects, and exiting with its parent."""
import asyncio
import io
import os
import signal
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

import allow_proxy as ap

PROXY = ap.__file__

from tests.helpers import DispatchTestCase


class AllowProxyTest(DispatchTestCase):
    def test_parse_args_hosts(self):
        port, mode, hosts = ap.parse_args(["1234", "hosts", "a,b"])
        self.assertEqual(port, 1234)
        self.assertEqual(mode, "hosts")
        self.assertEqual(hosts, frozenset({"a", "b"}))

    def test_parse_args_public(self):
        port, mode, hosts = ap.parse_args(["1234", "public"])
        self.assertEqual((port, mode), (1234, "public"))
        self.assertEqual(hosts, frozenset())

    def test_parse_args_unknown_mode_exits(self):
        with self.assertRaises(SystemExit):
            ap.parse_args(["1234", "bogus"])

    def test_allowed_hosts_mode(self):
        hosts = ("api.deepseek.com",)
        self.assertTrue(ap.allowed("api.deepseek.com", "hosts", hosts=hosts))
        self.assertFalse(ap.allowed("example.com", "hosts", hosts=hosts))

    def test_allowed_public_mode(self):
        resolve_public = lambda h, p: [(0, 0, 0, "", ("93.184.216.34", p))]
        resolve_private = lambda h, p: [(0, 0, 0, "", ("192.168.1.1", p))]
        self.assertTrue(ap.allowed("example.com", "public", resolve=resolve_public))
        self.assertFalse(ap.allowed("example.com", "public", resolve=resolve_private))


class ProxyHandlerTest(DispatchTestCase):
    """The proxy connects only to port 443, and in public mode to the address it checked."""

    def connect(self, mode, request, answers, hosts=frozenset()):
        calls = []
        resolved = iter(answers)

        def fake_resolve(host, port):
            return [(0, 0, 0, "", (next(resolved), port))]

        async def fake_open(host, port):
            calls.append((host, port))
            raise OSError("not really connecting")

        real_open = asyncio.open_connection   # the patch below replaces it for the proxy and for us

        async def go():
            server = await asyncio.start_server(ap.make_handler(mode, hosts), "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            reader, writer = await real_open("127.0.0.1", port)
            writer.write(request)
            await writer.drain()
            reply = await reader.read(100)
            writer.close()
            server.close()
            await server.wait_closed()
            return reply

        with mock.patch.object(ap.socket, "getaddrinfo", side_effect=fake_resolve), \
             mock.patch.object(ap.asyncio, "open_connection", side_effect=fake_open), \
             redirect_stdout(io.StringIO()):
            reply = asyncio.run(go())
        return reply, calls

    def test_public_mode_connects_to_the_checked_address(self):
        # A rebinding name: public the first time it is looked up, local the second.
        _reply, calls = self.connect("public", b"CONNECT rebind.example:443 HTTP/1.1\r\n\r\n",
                                     ["93.184.216.34", "127.0.0.1"])
        self.assertEqual(calls, [("93.184.216.34", 443)])

    def test_only_port_443(self):
        for mode, hosts in (("public", frozenset()), ("hosts", frozenset({"api.example.com"}))):
            reply, calls = self.connect(mode, b"CONNECT api.example.com:22 HTTP/1.1\r\n\r\n",
                                        ["93.184.216.34"], hosts)
            self.assertIn(b"403", reply, mode)
            self.assertEqual(calls, [], mode)

    def test_hosts_mode_connects_by_name(self):
        _reply, calls = self.connect("hosts", b"CONNECT api.example.com:443 HTTP/1.1\r\n\r\n",
                                     [], frozenset({"api.example.com"}))
        self.assertEqual(calls, [("api.example.com", 443)])


class ProxyExitsWithParentTest(DispatchTestCase):
    def test_proxy_stops_when_its_parent_is_gone(self):
        parent = subprocess.run(
            [sys.executable, "-c",
             "import socket, subprocess, sys\n"
             "s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()\n"
             f"p = subprocess.Popen([sys.executable, '-I', {str(PROXY)!r}, str(port), 'public'],"
             " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
             "print(p.pid, flush=True)\n"
             "import time; time.sleep(1.5)\n"],   # long enough for the proxy to see its real parent
            capture_output=True, text=True, timeout=10)
        pid = int(parent.stdout.strip())
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.2)
        os.kill(pid, signal.SIGKILL)
        self.fail("the proxy kept running after its parent exited")
