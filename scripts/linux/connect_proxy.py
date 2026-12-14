#!/usr/bin/python3
"""Loopback HTTPS CONNECT adapter for a verified VPS Link SSH tunnel."""
import argparse
import asyncio
import os
import re
import subprocess
from pathlib import Path

from panel_linux import Cfg, ListenerError, get_listener, parse_ssh_config


async def socks_connect(reader, writer, host):
    # SOCKS5 domain address keeps name resolution at the remote SSH endpoint.
    writer.write(b"\x05\x01\x00")
    if await reader.readexactly(2) != b"\x05\x00":
        raise OSError("SOCKS5 greeting rejected")
    writer.write(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + b"\x01\xbb")
    reply = await reader.readexactly(4)
    if reply[:3] != b"\x05\x00\x00":
        raise OSError("SOCKS5 connection rejected")
    length = {1: 4, 4: 16}.get(reply[3])
    if reply[3] == 3:
        length = (await reader.readexactly(1))[0]
    if not length:
        raise OSError("Invalid SOCKS5 address")
    await reader.readexactly(length + 2)


async def copy_stream(reader, writer):
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()


async def handle(client, downstream, cfg):
    upstream = None
    tasks = []
    established = False
    try:
        header = await asyncio.wait_for(client.readuntil(b"\r\n\r\n"), 10)
        request = re.fullmatch(rb"CONNECT ([a-zA-Z0-9.-]{1,253}):443 HTTP/1\.[01]",
                               header.split(b"\r\n", 1)[0])
        if not request:
            downstream.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            return
        if not await asyncio.to_thread(get_listener, cfg):
            raise ListenerError("SSH tunnel unavailable")
        remote, upstream = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", cfg.proxy_port), 5)
        await asyncio.wait_for(socks_connect(remote, upstream, request[1]), 12)
        downstream.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        established = True
        tasks = [asyncio.create_task(copy_stream(client, upstream)),
                 asyncio.create_task(copy_stream(remote, downstream))]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except (OSError, ListenerError, subprocess.SubprocessError, asyncio.IncompleteReadError,
            asyncio.LimitOverrunError, asyncio.TimeoutError):
        if not established:
            downstream.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
    finally:
        for task in tasks:
            task.cancel()
        if upstream:
            upstream.close()
        downstream.close()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


async def serve(cfg, port):
    server = await asyncio.start_server(
        lambda r, w: handle(r, w, cfg), "127.0.0.1", port, limit=16384)
    async with server:
        await server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--port", type=int, default=11881)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", args.profile):
        parser.error("Invalid profile name")
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    path = data / "vps-link" / "profiles" / args.profile / "ssh_config"
    alias = f"vps-link-{args.profile}"
    try:
        profile = parse_ssh_config(path, alias)
        socks = profile["proxy_port"]
        if not socks or not 1 <= socks <= 65535 or not 1 <= args.port <= 65535 or args.port == socks:
            parser.error("Expected distinct, valid CONNECT and DynamicForward ports")
        cfg = Cfg(profile["hostname"], profile["port"] or 22, socks, "Ssh", None, str(path), alias)
        asyncio.run(serve(cfg, args.port))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
