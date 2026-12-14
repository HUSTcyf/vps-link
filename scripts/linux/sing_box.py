#!/usr/bin/python3
"""Optional sing-box launcher for a user-owned HY2 and VLESS Vision endpoint."""
import argparse
import base64
import getpass
import ipaddress
import json
import os
import resource
import subprocess
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from link_profile import load_mixed, parse_ssh_config, profile_dir


def build_settings(address, server_port, port, interface, auth):
    """Construct only the two approved outbound types. No direct fallback."""
    if auth["server"] != address:
        raise ValueError("Profile address changed.")
    if len(base64.b64decode(auth["hy_pin"], validate=True)) != 32:
        raise ValueError("Invalid certificate public key pin.")
    if not all(auth[k] for k in ("hy_pass", "hy_name", "vless_id", "reality_public", "reality_name")):
        raise ValueError("Missing client parameters.")
    peer = {"server": address, "server_port": server_port}
    if interface:
        peer["bind_interface"] = interface
    hy = {
        **peer, "type": "hysteria2", "tag": "hy2", "password": auth["hy_pass"],
        "tls": {"enabled": True, "server_name": auth["hy_name"], "alpn": ["h3"],
                "certificate_public_key_sha256": [auth["hy_pin"]]},
    }
    vl = {
        **peer, "type": "vless", "tag": "vless", "uuid": auth["vless_id"], "flow": "xtls-rprx-vision",
        "tls": {"enabled": True, "server_name": auth["reality_name"],
                "utls": {"enabled": True, "fingerprint": "chrome"},
                "reality": {"enabled": True, "public_key": auth["reality_public"],
                            "short_id": auth["reality_short"]}},
    }
    auto = {"type": "urltest", "tag": "auto", "outbounds": ["hy2", "vless"],
            "url": "https://www.google.com/generate_204", "interval": "30s",
            "interrupt_exist_connections": False}
    return {
        "log": {"disabled": True},
        "inbounds": [{"type": "mixed", "listen": "127.0.0.1", "listen_port": port}],
        "outbounds": [auto, hy, vl],
        "route": {"final": "auto"},
    }


def prompt_client(address):
    if not sys.stdin.isatty():
        raise ValueError("Use a private terminal.")
    warnings.simplefilter("error", getpass.GetPassWarning)
    fields = (("hy_pass", "HY2 password"), ("hy_name", "HY2 server name"),
              ("hy_pin", "HY2 TLS SPKI SHA-256 (base64)"), ("vless_id", "VLESS UUID"),
              ("reality_name", "REALITY server name"), ("reality_public", "REALITY public key"),
              ("reality_short", "REALITY short ID"))
    return {"server": address, **{key: getpass.getpass(label + " > ") for key, label in fields}}


def launch(binary, raw):
    # A single pipe write keeps credentials out of files, argv and environment.
    rd, wr = os.pipe()
    if len(raw) > os.fpathconf(wr, "PC_PIPE_BUF") or os.write(wr, raw) != len(raw):
        raise ValueError("Unexpected settings size.")
    os.close(wr)
    os.dup2(rd, 0)
    os.close(rd)
    os.execv(binary, [binary, "run", "-c", "stdin"])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=("store", "check", "run"))
    ap.add_argument("--profile", required=True)
    ap.add_argument("--server-port", type=int, required=True, help="Shared UDP/TCP server port")
    args = ap.parse_args()
    if not 1 <= args.server_port <= 65535:
        ap.error("Invalid server port.")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            del os.environ[name]
    try:
        import secretstorage
    except ImportError:
        ap.error("Install python3-secretstorage for the desktop keyring.")
    folder = profile_dir(args.profile)
    port, path, interface = load_mixed(folder / "mixed.json")
    binary = str(Path.home() / ".local/bin/sing-box")
    if not os.path.samefile(binary, path):
        ap.error("The registered client must match ~/.local/bin/sing-box.")
    ssh = parse_ssh_config(folder / "ssh_config", "vps-link-" + args.profile)
    address = str(ipaddress.IPv4Address(ssh["hostname"]))
    attrs = {"application": "vps-link", "profile": args.profile, "type": "sing-box"}
    collection = secretstorage.get_default_collection(secretstorage.dbus_init())
    if collection.is_locked():
        ap.error("Unlock the desktop keyring first.")
    items = list(collection.search_items(attrs))
    if args.action == "store":
        if items:
            ap.error("Profile already exists in the keyring. No changes made.")
        auth = prompt_client(address)
    else:
        if len(items) != 1 or items[0].is_locked():
            ap.error("Expected one unlocked client entry for this profile.")
        auth = json.loads(items[0].get_secret())
    cfg = build_settings(address, args.server_port, port, interface, auth)
    raw = json.dumps(cfg, separators=(",", ":")).encode()
    result = subprocess.run([binary, "check", "-c", "stdin"], input=raw, timeout=10,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        ap.error("sing-box rejected the configuration. No changes made.")
    if args.action == "store":
        collection.create_item(f"VPS Link - {args.profile} - sing-box", attrs,
                               json.dumps(auth).encode(), replace=False, content_type="application/json")
        print("Client saved in the desktop keyring.")
    elif args.action == "check":
        print("sing-box configuration OK")
    else:
        launch(binary, raw)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Library and validator exceptions may contain user-controlled secrets.
        sys.exit(f"Client setup failed ({type(exc).__name__}). Check the profile and keyring.")
