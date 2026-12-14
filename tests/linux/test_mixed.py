#!/usr/bin/python3
"""Offline mixed proxy selection, CLI fallback and keyring launcher checks."""
import base64
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts/linux"
sys.path.insert(0, str(SCRIPTS))
import link_profile
import panel_linux
import sing_box


class TestMixed(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="vps link ")
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.env = {"HOME": folder.name, "XDG_DATA_HOME": str(self.home / "data"),
                    "PATH": "/usr/bin:/bin", "https_proxy": "http://127.0.0.1:7890"}
        self.profile = self.home / "data/vps-link/profiles/home"
        self.profile.mkdir(parents=True)
        (self.profile / "ssh_config").write_text(
            "Host vps-link-home\n HostName 192.0.2.42\n Port 443\n DynamicForward 127.0.0.1:11880\n")
        self.sock = socket.socket()
        self.addCleanup(self.sock.close)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.path = self.profile / "mixed.json"
        self.mixed = {"port": self.port, "client_path": sys.executable, "interface": "lo"}
        self.path.write_text(json.dumps(self.mixed))
        cli = self.home / ".codex/packages/standalone/current/bin/codex"
        cli.parent.mkdir(parents=True)
        cli.write_text('#!/bin/sh\nprintf "%s %s\\n" "$https_proxy" "$HTTPS_PROXY"\n')
        cli.chmod(0o700)
        self.cmd = self.home / "codex"
        self.cmd.symlink_to(SCRIPTS / "codex-vps.sh")

    def cli(self, **overrides):
        return subprocess.run([self.cmd, "--version"], cwd="/", env={**self.env, **overrides},
                              text=True, capture_output=True, timeout=8)

    def test_verified_mixed_and_explicit_ssh(self):
        self.sock.listen()
        for env, port in [({}, self.port), ({"VPS_LINK_USE_SSH": "1"}, 11881)]:
            result = self.cli(**env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.split(), [f"http://127.0.0.1:{port}"] * 2)
        with patch.dict(os.environ, self.env, clear=True):
            args = SimpleNamespace(profile="home", ssh_config=None, mode=None, server=None,
                                   ssh_port=None, client_path=None, proxy_port=None, expected_exit=None)
            mixed = panel_linux.build_cfg(args)
            self.assertEqual((mixed.mode, mixed.interface, mixed.proxy_port), ("Http", "lo", self.port))
            args.mode = "Ssh"
            self.assertEqual(panel_linux.build_cfg(args).proxy_url(), "socks5h://127.0.0.1:11880")

    def test_absent_listener_falls_back_only_to_ssh(self):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SSH", result.stderr)
        self.assertEqual(result.stdout.split(), ["http://127.0.0.1:11881"] * 2)

    def test_mixed_check_never_loads_gtk(self):
        self.sock.listen()
        code = ('import sys, panel_linux\n'
                'panel_linux.main(["--profile", "home", "--mixed-url"])\n'
                'assert "gi" not in sys.modules')
        result = subprocess.run([sys.executable, "-B", "-c", code], cwd=SCRIPTS, env=self.env,
                                text=True, capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f"http://127.0.0.1:{self.port}")

    def test_unregistered_profile_keeps_ssh_default(self):
        self.path.unlink()
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout.split(), ["http://127.0.0.1:11881"] * 2)

    def test_wrong_owner_stops_launch(self):
        self.sock.listen()
        self.path.write_text(json.dumps({**self.mixed, "client_path": "/bin/sh"}))
        result = self.cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)

    def test_metadata_rejects_secrets_and_invalid_values(self):
        for extra in ({"port": 0}, {"port": True}, {"port": 65536}, {"client_path": "relative"},
                      {"interface": "../bad"}, {"password": "fake-value"}):
            with self.subTest(extra=extra):
                self.path.write_text(json.dumps({**self.mixed, **extra}))
                with self.assertRaises(ValueError):
                    link_profile.load_mixed(self.path)
        bad = self.cli()
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn("fake-value", bad.stdout + bad.stderr)

    def test_device_for_mixed_probes(self):
        cfg = panel_linux.Cfg("192.0.2.42", 443, self.port, "Http", None, None, None,
                              sys.executable, "lo")
        with patch.object(panel_linux, "get_listener", return_value=("test", 123)), \
             patch.object(panel_linux, "local_ip_toward", return_value="127.0.0.1") as route, \
             patch.object(panel_linux, "nic_for_ip", return_value="lo"):
            self.assertEqual(panel_linux.local_status(cfg)[-2:], ("lo", "127.0.0.1"))
            route.assert_called_once_with(cfg.server, 443, "lo")


class TestKeyringClient(unittest.TestCase):
    def setUp(self):
        self.addr = "192.0.2.42"
        self.auth = {"server": self.addr, "hy_pass": "fixture-only", "hy_name": "example.test",
                     "hy_pin": base64.b64encode(bytes(32)).decode(), "vless_id": "fixture-id",
                     "reality_name": "example.test", "reality_public": "fixture-public",
                     "reality_short": "1234"}

    def test_dual_transport_settings(self):
        cfg = sing_box.build_settings(self.addr, 443, 11882, "eth0", self.auth)
        self.assertEqual(cfg["inbounds"], [{"type": "mixed", "listen": "127.0.0.1", "listen_port": 11882}])
        auto, hy, vl = cfg["outbounds"]
        self.assertEqual(auto["outbounds"], [hy["tag"], vl["tag"]])
        self.assertEqual((cfg["route"]["final"], auto["interval"]), (auto["tag"], "30s"))
        self.assertFalse(auto["interrupt_exist_connections"])
        self.assertEqual(hy["tls"]["certificate_public_key_sha256"], [self.auth["hy_pin"]])
        self.assertEqual(vl["flow"], "xtls-rprx-vision")
        self.assertTrue(vl["tls"]["reality"]["enabled"])
        for outbound in (hy, vl):
            self.assertEqual(outbound["bind_interface"], "eth0")
            self.assertTrue(outbound["tls"]["enabled"])
            self.assertFalse(outbound["tls"].get("insecure"))

    def test_wrong_endpoint_or_invalid_pin(self):
        for update in ({"server": "203.0.113.8"}, {"hy_pin": ""}, {"hy_pass": ""}):
            with self.assertRaises(ValueError):
                sing_box.build_settings(self.addr, 443, 11882, None, {**self.auth, **update})

    def test_prompt_requires_terminal(self):
        with patch.object(sys.stdin, "isatty", return_value=False), \
             patch.object(sing_box.getpass, "getpass") as prompt, self.assertRaises(ValueError):
            sing_box.prompt_client(self.addr)
        prompt.assert_not_called()

    @contextlib.contextmanager
    def fake_client(self, action):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            folder = root / "vps-link/profiles/home"
            folder.mkdir(parents=True)
            (folder / "ssh_config").write_text("Host vps-link-home\n HostName 192.0.2.42\n")
            (folder / "mixed.json").write_text(json.dumps({"port": 11882, "client_path": "/test/client"}))
            storage = Mock()
            collection = storage.get_default_collection.return_value
            collection.is_locked.return_value = False
            item = Mock()
            item.is_locked.return_value = False
            item.get_secret.return_value = json.dumps(self.auth).encode()
            collection.search_items.return_value = [item]
            with patch.dict(os.environ, {"XDG_DATA_HOME": d, "HTTPS_PROXY": "unused"}), \
                 patch.dict(sys.modules, {"secretstorage": storage}), \
                 patch.object(sing_box.os.path, "samefile", return_value=True), \
                 patch.object(sing_box.resource, "setrlimit"), \
                 patch.object(sing_box.subprocess, "run", return_value=Mock(returncode=0)) as check, \
                 patch.object(sing_box, "launch") as launch, \
                 patch.object(sys, "argv", ["sing_box.py", action, "--profile", "home", "--server-port", "443"]):
                yield collection, check, launch

    def test_check_and_run_use_private_stdin(self):
        with self.fake_client("run") as (collection, check, launch):
            sing_box.main()
            self.assertNotIn("HTTPS_PROXY", os.environ)
            self.assertNotIn("fixture-only", str(check.call_args.args))
            self.assertEqual(check.call_args.kwargs["input"], launch.call_args.args[1])
            self.assertNotIn("fixture-only", launch.call_args.args[0])
            collection.is_locked.return_value = True
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                sing_box.main()
            collection.is_locked.return_value = False
            collection.search_items.return_value = []
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                sing_box.main()
            launch.assert_called_once()
            collection.create_item.assert_not_called()

    def test_store_validates_before_writing_and_never_overwrites(self):
        output = io.StringIO()
        with self.fake_client("store") as (collection, check, launch), \
             patch.object(sing_box, "prompt_client", return_value=self.auth) as prompt, \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            with self.assertRaises(SystemExit):
                sing_box.main()
            prompt.assert_not_called()
            collection.search_items.return_value = []
            check.return_value.returncode = 1
            with self.assertRaises(SystemExit):
                sing_box.main()
            collection.create_item.assert_not_called()
            check.return_value.returncode = 0
            sing_box.main()
            collection.create_item.assert_called_once()
            self.assertFalse(collection.create_item.call_args.kwargs["replace"])
            self.assertEqual(json.loads(collection.create_item.call_args.args[2]), self.auth)
            launch.assert_not_called()
        self.assertNotIn("fixture-only", output.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
