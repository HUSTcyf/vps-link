#!/usr/bin/env python3
"""Linux 面板离线自检：使用本地临时数据和模拟响应，不打开窗口、不访问外网。

运行：python3 tests/linux/test_panel_linux.py
"""
import importlib.util
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
PANEL = os.path.join(HERE, "..", "..", "scripts", "linux", "panel_linux.py")
LAUNCHER = os.path.join(os.path.dirname(PANEL), "panel.sh")
spec = importlib.util.spec_from_file_location("panel_linux", PANEL)
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)
import link_profile


class TestPanelLinux(unittest.TestCase):
    def test_parse_ssh_config(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "ssh_config")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(
                    "Host other\n  HostName 198.51.100.9\n  Port 22\n"
                    "Host vps-link-home\n  HostName 203.0.113.42\n  Port 443\n"
                    "  User root\n  DynamicForward 127.0.0.1:11880\n")
            got = panel.parse_ssh_config(path, "vps-link-home")
        self.assertEqual(got["hostname"], "203.0.113.42")
        self.assertEqual(got["port"], 443)
        self.assertEqual(got["user"], "root")
        self.assertEqual(got["proxy_port"], 11880)

    def test_forward_syntax(self):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d, "ssh_config")
            config.write_text("Host demo\n DynamicForward=127.0.0.1:2255 # loopback\n")
            self.assertEqual(panel.parse_ssh_config(config, "demo")["proxy_port"], 2255)
            for forward in ["0.0.0.0:2255", "2255\n DynamicForward 2256"]:
                config.write_text(f"Host demo\n DynamicForward {forward}\n")
                with self.assertRaises(ValueError):
                    panel.parse_ssh_config(config, "demo")

    def test_proxy_url(self):
        cfg = panel.Cfg("203.0.113.42", 443, 11880, "Ssh", None, None, "vps-link-home")
        self.assertEqual(cfg.proxy_url(), "socks5h://127.0.0.1:11880")
        cfg.mode = "Http"
        self.assertEqual(cfg.proxy_url(), "http://127.0.0.1:11880")
        self.assertEqual(cfg.expected_exit, "203.0.113.42")

    def test_no_listener_on_free_port(self):
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            cfg = panel.Cfg("203.0.113.42", 443, reserved.getsockname()[1], "Ssh",
                            None, None, "vps-link-home")
            self.assertIsNone(panel.get_listener(cfg))

    def test_formatters(self):
        self.assertEqual(panel._fmt_1dp(0.0), "0")
        self.assertEqual(panel._fmt_1dp(33.333), "33.3")
        self.assertEqual(panel._fmt_mbps(18.2), "18.2")
        self.assertEqual(panel._fmt_mbps(20.0), "20")

    def test_launcher(self):
        result = subprocess.run(["sh", LAUNCHER, "--help"], cwd="/",
                                env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--profile", result.stdout)
        self.assertTrue(os.access(LAUNCHER, os.X_OK))

    def test_ssh_identity(self):
        cfg = panel.Cfg("203.0.113.42", 443, 11880, "Ssh", None,
                        "/profiles/home/ssh_config", "vps-link-home")
        args = ["ssh", "-N", "-F", cfg.ssh_config_path, cfg.host_alias]
        self.assertTrue(link_profile.ssh_matches(cfg, args))
        self.assertFalse(link_profile.ssh_matches(cfg, args[:-1] + ["vps-link-home2"]))
        self.assertFalse(link_profile.ssh_matches(cfg, args[:3] + ["/other/ssh_config", cfg.host_alias]))
        self.assertFalse(link_profile.ssh_matches(cfg, ["ssh", "-D", "127.0.0.1:11880", "other"]))

    @patch.object(panel.subprocess, "run")
    def test_ambiguous_owner(self, run):
        cfg = panel.Cfg("203.0.113.42", 443, 11880, "Socks", None, None, None, sys.executable)
        run.return_value.stdout = ('LISTEN 0 128 127.0.0.1:11880 0.0.0.0:* '
                                   f'users:(("proxy",pid={os.getpid()},fd=3),("other",pid=38,fd=3))')
        with self.assertRaises(panel.ListenerError):
            panel.get_listener(cfg)

    @patch.object(panel.subprocess, "run")
    def test_ssh_source_uses_established_owner(self, run):
        actual = '0 0 192.0.2.4:5000 203.0.113.42:443 users:(("ssh",pid=42,fd=3))'
        other = actual.replace("192.0.2.4", "192.0.2.5")
        run.return_value.stdout = actual + "\n" + other.replace("pid=42,", "pid=420,")
        self.assertEqual(panel.ssh_source(42, 443), "192.0.2.4")
        self.assertIsNone(panel.ssh_source(5, 443))
        run.return_value.stdout = actual + "\n" + other
        self.assertIsNone(panel.ssh_source(42, 443))

    @patch.object(panel.subprocess, "run")
    def test_ping_errors_are_not_packet_loss(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "time=21.8 ms")
        self.assertEqual(panel.ping_once("127.0.0.1"), 22)
        self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")
        self.assertNotIn("-I", run.call_args.args[0])
        panel.ping_once("203.0.113.42", "192.0.2.4")
        self.assertIn("-I 192.0.2.4", " ".join(run.call_args.args[0]))
        run.return_value = subprocess.CompletedProcess([], 1, "")
        self.assertIsNone(panel.ping_once("127.0.0.1"))
        run.return_value = subprocess.CompletedProcess([], 2, "")
        with self.assertRaises(RuntimeError):
            panel.ping_once("127.0.0.1")

    @patch.object(panel, "get_listener")
    @patch.object(panel, "curl_link")
    def test_download_checks(self, curl, listener):
        cfg = panel.Cfg("203.0.113.42", 443, 11880, "Ssh", None, None, "vps-link-home")
        listener.return_value = ("ssh", 42)
        check = dict(code=0, peer_ok=True, http=200, body=cfg.expected_exit)
        full = dict(code=0, peer_ok=True, http=200, total=2, size=10000000)
        for size, expected in [(10000000, 40.0), (9000, None)]:
            curl.side_effect = [check, dict(full, size=size)]
            self.assertEqual(panel.panel_test(cfg, 10)["mbps"], expected)
        for changes, reason in [({"code": 28, "size": 495278, "total": 40}, "下载超时"),
                                ({"code": 18}, "下载中断 (curl 18)"),
                                ({"peer_ok": False}, "代理端口不符"),
                                ({"http": 403}, "HTTP 403"),
                                ({"total": 0}, "耗时无效"),
                                ({"size": 9999999}, "下载字节数不符")]:
            curl.side_effect = [check, {**full, **changes}]
            result = panel.panel_test(cfg, 10)
            self.assertIsNone(result["mbps"])
            self.assertEqual(panel.download_problem(result["download"]), reason)
        for bad in [dict(check, body="192.0.2.10"), dict(check, peer_ok=False)]:
            curl.reset_mock()
            curl.side_effect = [bad]
            with self.assertRaises(RuntimeError):
                panel.panel_test(cfg, 10)
            curl.assert_called_once()
        curl.reset_mock()
        listener.side_effect = [("ssh", 42), ("ssh", 43)]
        curl.side_effect = [check, full]
        with self.assertRaises(RuntimeError):
            panel.panel_test(cfg, 10)
        curl.assert_called_once()

    def test_existing_client_path(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            cfg = panel.Cfg("127.0.0.1", 22, listener.getsockname()[1], "Http",
                            None, None, None, sys.executable)
            self.assertEqual(panel.get_listener(cfg)[1], os.getpid())
            for path in (None, "/bin/sh"):
                cfg.client_path = path
                with self.assertRaises(panel.ListenerError):
                    panel.get_listener(cfg)

    def test_launcher_profile_selection(self):
        with tempfile.TemporaryDirectory(prefix="panel data ") as d:
            env = {"PATH": "/usr/bin:/bin", "XDG_DATA_HOME": d}
            profiles = Path(d, "vps-link", "profiles")
            for profile, port in [("home", 0), ("default", 65536)]:
                folder = profiles / profile
                folder.mkdir(parents=True)
                (folder / "ssh_config").write_text(
                    f"Host vps-link-{profile}\n  HostName 127.0.0.1\n  Port {port}\n")
                result = subprocess.run([LAUNCHER], cwd="/", env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("65535", result.stderr)
                (folder / "ssh_config").write_text("")
            for name in ["missing", "../home"]:
                result = subprocess.run([LAUNCHER, "--profile", name], env=env,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn("missing" if name == "missing" else "配置名", result.stderr)

    @patch.object(panel.select, "select", return_value=([1], [], []))
    @patch.object(panel.os, "read", side_effect=[b"203.0.113.42", b""])
    @patch.object(panel.subprocess, "Popen")
    def test_curl_metrics_and_close(self, popen, read, select):
        cfg = panel.Cfg("203.0.113.42", 443, 11880, "Ssh", None, None, "vps-link-home")
        proc = popen.return_value.__enter__.return_value
        proc.returncode = 0
        proc.poll.return_value = 0
        proc.communicate.return_value = (b"", b"LINK:200|127.0.0.1|11880|0.25|2|12")
        result = panel.curl_link("https://example.invalid/", cfg.proxy_url(), cfg)
        self.assertTrue(result["peer_ok"])
        self.assertEqual(result["body"], cfg.expected_exit)
        self.assertEqual(result["first_byte"], 0.25)
        self.assertEqual(result["total"], 2)
        argv = popen.call_args.args[0]
        self.assertEqual(argv[argv.index("--proxy") + 1], cfg.proxy_url())
        self.assertEqual(argv[argv.index("--max-time") + 1], "12")
        closed = panel.Event()
        closed.set()
        with self.assertRaises(RuntimeError):
            panel.curl_link("https://example.invalid/", cfg.proxy_url(), cfg, closed=closed)
        popen.assert_called_once()

    @patch.object(panel.select, "select", return_value=([1], [], []))
    @patch.object(panel.os, "read", side_effect=[b"\xff" * 5, b"\x00" * 5, b""])
    @patch.object(panel.subprocess, "Popen")
    def test_slow_download_keeps_progress_and_can_cancel(self, popen, read, select):
        cfg = panel.Cfg("203.0.113.42", 443, 11880, "Ssh", None, None, "vps-link-home")
        proc = popen.return_value.__enter__.return_value
        proc.returncode = 0
        proc.poll.return_value = 0
        proc.communicate.return_value = (b"", b"LINK:200|127.0.0.1|11880|2|61|10")
        counts = []
        with patch.object(panel.time, "monotonic", side_effect=[0, 0, 30, 30, 60, 61]):
            result = panel.curl_link("https://example.invalid/", cfg.proxy_url(), cfg,
                                     download_bytes=10, progress=counts.append)
        argv = popen.call_args.args[0]
        self.assertNotIn("--max-time", argv)
        self.assertIn("--no-buffer", argv)
        self.assertEqual(argv[argv.index("--speed-limit") + 1], "1")
        self.assertEqual(argv[argv.index("--speed-time") + 1], "40")
        self.assertEqual(argv[argv.index("--max-filesize") + 1], "10")
        self.assertEqual(counts, [5, 10])
        self.assertEqual((result["total"], result["size"], result["body"]), (61, 10, ""))
        read.side_effect = [b"short", b""]
        with self.assertRaisesRegex(ValueError, "Inconsistent transfer size"):
            panel.curl_link("https://example.invalid/", cfg.proxy_url(), cfg, download_bytes=10)
        stop = panel.Event()
        read.side_effect = [b"1"]
        proc.poll.return_value = None
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            panel.curl_link("https://example.invalid/", cfg.proxy_url(), cfg, download_bytes=10,
                            closed=stop, progress=lambda n: stop.set())
        proc.kill.assert_called_once()

    @patch.object(panel.select, "select", return_value=([], [], []))
    @patch.object(panel.subprocess, "Popen")
    def test_stalled_process_watchdog(self, popen, select):
        cfg = panel.Cfg("203.0.113.42", 443, 11880, "Ssh", None, None, "vps-link-home")
        proc = popen.return_value.__enter__.return_value
        proc.poll.return_value = None
        with patch.object(panel.time, "monotonic", side_effect=[0, 46, 61]):
            with self.assertRaises(subprocess.TimeoutExpired):
                panel.curl_link("https://example.invalid/", cfg.proxy_url(), cfg, download_bytes=10)
        select.assert_called_once()
        proc.kill.assert_called_once()

    def test_integer_chart_ticks(self):
        for peak in [0, 1, 2, 7, 42, 150, 999, 2000]:
            ticks = panel.chart_ticks(peak)
            self.assertEqual(ticks[0], 0)
            self.assertGreaterEqual(ticks[-1], peak)
            self.assertTrue(all(isinstance(v, int) for v in ticks))
            self.assertEqual(ticks, sorted(set(ticks)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
