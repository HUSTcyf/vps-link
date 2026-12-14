#!/usr/bin/python3
"""Offline CONNECT tests. All listeners use ephemeral loopback ports."""
import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts/linux"
sys.path.insert(0, str(SCRIPTS))
import connect_proxy as proxy


class TestLauncher(unittest.TestCase):
    def test_cli_environment_and_arguments(self):
        with tempfile.TemporaryDirectory() as home:
            cli = Path(home) / ".codex/packages/standalone/current/bin/codex"
            cli.parent.mkdir(parents=True)
            cli.write_text("#!/usr/bin/python3\nimport json, os, sys\n"
                           "print(json.dumps([sys.argv[1:], {k:v for k,v in os.environ.items() "
                           "if k.lower().endswith('_proxy')}]))\n")
            cli.chmod(0o700)
            env = {"HOME": home, "PATH": "/usr/bin:/bin"}
            for name in ("http_proxy", "https_proxy", "all_proxy"):
                env[name] = env[name.upper()] = "http://127.0.0.1:7890"
            for args in (["exec", "keep spaces"], ["resume"], ["--no-daemon", "exec"],
                         ["--remote=ws://localhost"], ["app-server", "daemon", "version"]):
                with self.subTest(args=args):
                    out = subprocess.check_output([SCRIPTS / "codex-vps.sh", *args], env=env)
                    actual, proxies = json.loads(out)
                    expected = ["--no-daemon", *args] if args[0] in ("exec", "resume") else args
                    self.assertEqual(actual, expected)
                    self.assertEqual(proxies, {"https_proxy": "http://127.0.0.1:11881",
                                               "HTTPS_PROXY": "http://127.0.0.1:11881"})


class TestConnectProxy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.attempts = []
        self.reply = b"\x05\x00\x00\x01" + bytes(6)

        async def socks(reader, writer):
            try:
                greeting = await reader.readexactly(3)
                writer.write(b"\x05\x00")
                request = await reader.readexactly(5)
                address = await reader.readexactly(request[-1] + 2)
                self.attempts.append((greeting, request, address))
                writer.write(self.reply)
                while data := await reader.read(65536):
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()

        self.socks = await asyncio.start_server(socks, "127.0.0.1", 0)
        cfg = proxy.Cfg("192.0.2.1", 22, self.socks.sockets[0].getsockname()[1],
                        "Ssh", None, None, "vps-link-test")
        owner = patch.object(proxy, "get_listener", return_value=("ssh", 42))
        self.owner = owner.start()
        self.addCleanup(owner.stop)
        self.server = await asyncio.start_server(
            lambda r, w: proxy.handle(r, w, cfg), "127.0.0.1", 0)
        self.read, self.write = await asyncio.open_connection(
            "127.0.0.1", self.server.sockets[0].getsockname()[1])

    async def asyncTearDown(self):
        self.write.close()
        await self.write.wait_closed()
        for server in (self.server, self.socks):
            server.close()
            await server.wait_closed()

    async def request(self, line=b"CONNECT example.org:443 HTTP/1.1", payload=b""):
        self.write.write(line + b"\r\nHost: example.org:443\r\n\r\n" + payload)
        return await asyncio.wait_for(self.read.readuntil(b"\r\n\r\n"), 3)

    async def test_tunnel(self):
        payload = b"\x16\x03\x01" + bytes(range(256)) * 400
        self.assertTrue((await self.request(payload=payload)).startswith(b"HTTP/1.1 200 "))
        self.assertEqual(await asyncio.wait_for(self.read.readexactly(len(payload)), 3), payload)
        self.assertEqual(self.attempts, [(b"\x05\x01\x00", b"\x05\x01\x00\x03\x0b",
                                          b"example.org\x01\xbb")])
        self.write.write(b"next")
        self.assertEqual(await asyncio.wait_for(self.read.readexactly(4), 3), b"next")

    async def test_other_port(self):
        self.assertIn(b" 403 ", await self.request(b"CONNECT example.org:22 HTTP/1.1"))
        self.assertFalse(self.attempts)

    async def test_unsupported_method(self):
        self.assertIn(b" 403 ", await self.request(b"GET http://example.org/ HTTP/1.1"))
        self.assertFalse(self.attempts)

    async def test_missing_listener(self):
        self.owner.return_value = None
        self.assertIn(b" 502 ", await self.request())
        self.assertFalse(self.attempts)

    async def test_wrong_listener(self):
        self.owner.side_effect = proxy.ListenerError("different owner")
        self.assertIn(b" 502 ", await self.request())
        self.assertFalse(self.attempts)

    async def test_socks_rejection(self):
        self.reply = b"\x05\x05\x00\x01" + bytes(6)
        self.assertIn(b" 502 ", await self.request())


if __name__ == "__main__":
    unittest.main(verbosity=2)
