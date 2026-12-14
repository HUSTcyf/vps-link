"""Shared Linux profile loading and exact loopback listener checks. No UI imports."""
import json
import os
import re
import subprocess
from pathlib import Path


def profile_dir(name):
    if not name or "/" in name or name in (".", ".."):
        raise ValueError("配置名不能是路径。")
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "vps-link" / "profiles" / name


def load_mixed(path):
    """Read only the public listener metadata. Never load client secrets here."""
    settings = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(settings, dict) or settings.keys() - {"port", "client_path", "interface"}:
        raise ValueError("mixed.json 只接受 port、client_path 和 interface。")
    port, client = settings.get("port"), settings.get("client_path")
    interface = settings.get("interface")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("mixed.json 需要 1 到 65535 之间的整数端口。")
    if not isinstance(client, str) or not os.path.isabs(client) or "\0" in client:
        raise ValueError("mixed.json 需要客户端绝对路径。")
    if interface is not None and (not isinstance(interface, str)
                                  or not re.fullmatch(r"[\w.:-]{1,15}", interface)):
        raise ValueError("mixed.json 网卡名无效。")
    return port, client, interface


class ListenerError(Exception):
    pass


def parse_ssh_config(path, alias):
    """解析 ssh_config 中目标 Host 块的 HostName/Port/User/DynamicForward。"""
    wanted = {"hostname": None, "port": None, "user": None, "proxy_port": None}
    in_block = False
    seen_any_host = False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.partition("#")[0].strip()
            if not line:
                continue
            parts = re.split(r"\s*=\s*|\s+", line, maxsplit=1)
            if len(parts) < 2:
                continue
            key, val = parts[0].lower(), parts[1].strip('"')
            if key == "host":
                names = val.split()
                in_block = alias in names or (alias is None and not seen_any_host)
                seen_any_host = True
                continue
            if key == "match":
                in_block = False
            if not in_block:
                continue
            if key == "hostname":
                wanted["hostname"] = val
            elif key == "port":
                wanted["port"] = int(val)
            elif key == "user":
                wanted["user"] = val
            elif key == "dynamicforward":
                m = re.fullmatch(r"(?:(?:127\.0\.0\.1|localhost):)?(\d+)", val)
                if not m or wanted["proxy_port"] is not None:
                    raise ValueError("请在配置中指定一个回环 DynamicForward 端口。")
                wanted["proxy_port"] = int(m.group(1))
    return wanted


class Cfg:
    def __init__(self, server, ssh_port, proxy_port, mode, expected_exit,
                 ssh_config_path, host_alias, client_path=None, interface=None):
        self.server = server
        self.ssh_port = ssh_port
        self.proxy_port = proxy_port
        self.mode = mode
        self.expected_exit = expected_exit or server
        self.ssh_config_path = ssh_config_path
        self.host_alias = host_alias
        self.client_path = client_path
        self.interface = interface

    def proxy_url(self):
        scheme = "http" if self.mode == "Http" else "socks5h"
        return f"{scheme}://127.0.0.1:{self.proxy_port}"


def ssh_matches(cfg, argv):
    """Compare complete OpenSSH arguments, including the profile when configured."""
    def option(flag, value):
        return (flag + value in argv or
                any(a == flag and b == value for a, b in zip(argv, argv[1:])))

    if cfg.ssh_config_path:
        return (option("-F", cfg.ssh_config_path)
                and (not cfg.host_alias or cfg.host_alias in argv))
    return (option("-D", f"127.0.0.1:{cfg.proxy_port}")
            and any(a.split("@")[-1] == cfg.server for a in argv[1:]))


def get_listener(cfg):
    """Return the sole verified IPv4 loopback listener or None when idle."""
    out = subprocess.run(["ss", "-H", "-ltnp", f"sport = :{cfg.proxy_port}"],
                         capture_output=True, text=True, timeout=3, check=True).stdout
    rows = out.splitlines()
    if not rows:
        return None
    fields = rows[0].split()
    if len(rows) != 1 or len(fields) < 4 or fields[3] != f"127.0.0.1:{cfg.proxy_port}":
        raise ListenerError("Refusing a non-loopback or ambiguous listener.")
    owners = re.findall(r'\("([^"]+)",pid=(\d+),', rows[0])
    if len(owners) != 1:
        raise ListenerError("Listener owner cannot be verified.")
    comm, pid = owners[0]
    client = cfg.client_path or ("/usr/bin/ssh" if cfg.mode == "Ssh" else None)
    if not client or not os.path.samefile(f"/proc/{pid}/exe", client):
        raise ListenerError("Unexpected proxy executable.")
    if cfg.mode == "Ssh":
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            argv = os.fsdecode(fh.read()).rstrip("\0").split("\0")
        if comm != "ssh" or not ssh_matches(cfg, argv):
            raise ListenerError("Unexpected SSH profile.")
    return comm, int(pid)
