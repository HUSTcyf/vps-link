#!/usr/bin/python3
"""VPS Link Linux 监控面板。由 panel.sh 启动，关闭面板不停止隧道。"""
import argparse
import math
import os
import re
import secrets
import select
import socket
import subprocess
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

try:
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("PangoCairo", "1.0")
    gi.require_foreign("cairo")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango, PangoCairo
except (ImportError, ValueError):
    Gtk = None  # Offline tests and --help also work without a desktop.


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
                 ssh_config_path, host_alias, client_path=None):
        self.server = server
        self.ssh_port = ssh_port
        self.proxy_port = proxy_port
        self.mode = mode
        self.expected_exit = expected_exit or server
        self.ssh_config_path = ssh_config_path
        self.host_alias = host_alias
        self.client_path = client_path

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


def local_ip_toward(server, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((server, int(port)))  # UDP connect 仅选路由，不发送数据报（同 Windows 版）
        return sock.getsockname()[0]
    finally:
        sock.close()


def nic_for_ip(ip):
    if not ip:
        return None
    out = subprocess.run(["ip", "-o", "-4", "addr", "show"],
                         capture_output=True, text=True, timeout=3, check=True).stdout
    for line in out.splitlines():
        m = re.search(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)", line)
        if m and m.group(2) == ip:
            return m.group(1).split("@")[0]
    return None


def nic_counters(iface):
    with open("/proc/net/dev", encoding="utf-8") as fh:
        for line in fh:
            name, _, rest = line.partition(":")
            if name.strip() == iface:
                f = rest.split()
                return int(f[0]), int(f[8])  # rx_bytes, tx_bytes
    raise OSError(f"网卡 {iface} 不存在")


def ssh_source(pid, port):
    # ssh -B can select a different source from the default route through a TUN.
    sockets = subprocess.run(["ss", "-H", "-4", "-ntp", "state", "established",
                              f"dport = :{port}"], capture_output=True, text=True,
                             timeout=3, check=True).stdout
    sources = {row.split()[2].rsplit(":", 1)[0] for row in sockets.splitlines()
               if f'("ssh",pid={pid},' in row and len(row.split()) >= 5}
    return sources.pop() if len(sources) == 1 else None


def ping_once(server, source=None):
    bind = ["-I", source] if source else []
    r = subprocess.run(["ping", "-c", "1", "-W", "2", "-n", *bind, "--", server],
                       capture_output=True, text=True, timeout=5, env={**os.environ, "LC_ALL": "C"})
    if r.returncode == 1:
        return None
    m = re.search(r"time[=<]([\d.]+)\s*ms", r.stdout)
    if r.returncode or not m:
        raise RuntimeError("ICMP probe unavailable.")
    return round(float(m.group(1)))


LINK_RE = re.compile(r"LINK:(\d{3})\|([^|]*)\|(-?\d+)\|([.\d]+)\|([.\d]+)\|([0-9]+)")


def curl_link(url, proxy, cfg, download_bytes=0, closed=None, progress=None):
    limit = download_bytes or 256
    argv = ["curl", "-q", "--silent", "--proto", "=https",
            "--proxy", proxy, "--noproxy", "localhost.invalid",
            "--connect-timeout", "6", "--max-filesize", str(limit)]
    if download_bytes:
        argv += ["--no-buffer", "--speed-limit", "1", "--speed-time", "40"]
    else:
        argv += ["--max-time", "12"]
    # Keep the binary body separate from curl's transfer metrics.
    argv += ["--write-out", "%{stderr}LINK:%{http_code}|%{remote_ip}|%{remote_port}|"
             "%{time_starttransfer}|%{time_total}|%{size_download}", url]
    if closed and closed.is_set():
        raise RuntimeError("Test cancelled.")
    body = bytearray()
    received = 0
    # curl averages recent speeds before starting its low-speed timer.
    watchdog = 60 if download_bytes else 16
    deadline = time.monotonic() + watchdog
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as r:
        try:
            while True:
                if closed and closed.is_set():
                    raise RuntimeError("Test cancelled.")
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired("curl", watchdog)
                if not select.select([r.stdout], [], [], 0.2)[0]:
                    continue
                chunk = os.read(r.stdout.fileno(), 65536)
                if not chunk:
                    break
                received += len(chunk)
                if received > limit:
                    raise ValueError("Response exceeded the requested size.")
                if download_bytes:
                    deadline = time.monotonic() + watchdog
                    if progress:
                        progress(received)
                else:
                    body.extend(chunk)
            _, metrics = r.communicate(timeout=4)
        finally:
            if r.poll() is None:
                r.kill()
    m = LINK_RE.fullmatch(metrics.decode("ascii").strip())
    if not m:
        raise RuntimeError("Missing transfer metrics from curl.")
    if r.returncode == 0 and int(m[6]) != received:
        raise ValueError("Inconsistent transfer size.")
    peer_ok = m[2] == "127.0.0.1" and int(m[3]) == cfg.proxy_port
    return {"code": r.returncode, "peer_ok": peer_ok, "http": int(m[1]),
            "body": body.decode("ascii"), "first_byte": float(m[4]),
            "total": float(m[5]), "size": int(m[6])}


def panel_test(cfg, download_mb, closed=None, expected_listener=None, progress=None):
    """等价于 Test-VpsNetwork（面板只用出口核对与下载两段）。"""
    listener = get_listener(cfg)
    if not listener or (expected_listener and listener != expected_listener):
        raise RuntimeError("No matching proxy listener. No direct fallback.")
    proxy = cfg.proxy_url()
    ex = curl_link("https://api.ipify.org/", proxy, cfg, closed=closed)
    if ex["code"] != 0 or not ex["peer_ok"] or ex["http"] != 200:
        raise RuntimeError("Proxy exit check failed. No other web requests made.")
    if ex["body"].strip() != cfg.expected_exit:
        raise RuntimeError("Unexpected exit IP. No other web requests made.")
    mbps = None
    d = None
    if download_mb:
        if get_listener(cfg) != listener:
            raise RuntimeError("Proxy changed before download.")
        if progress:
            progress(0)
        url = ("https://speed.cloudflare.com/__down?bytes="
               + str(download_mb * 1000000) + "&r=" + secrets.token_hex(16))
        d = curl_link(url, proxy, cfg, download_bytes=download_mb * 1000000,
                      closed=closed, progress=progress)
        full = (d["code"] == 0 and d["peer_ok"] and d["http"] == 200
                and d["size"] == download_mb * 1000000 and d["total"] > 0)
        mbps = round(d["size"] * 8 / 1000000 / d["total"], 2) if full else None
    now = get_listener(cfg)
    if now != listener:
        raise RuntimeError("Proxy changed. Discard the measurements.")
    return {"exit_matched": True, "mbps": mbps, "download": d}


def _fmt_1dp(x):
    s = f"{x:.1f}"
    return s[:-2] if s.endswith(".0") else s


def _fmt_mbps(x):
    s = f"{x:.2f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def download_problem(d):
    if d["code"] == 28:
        return "下载超时"
    if d["code"] == 63:
        return "文件过大"
    if d["code"]:
        return f"下载中断 (curl {d['code']})"
    if not d["peer_ok"]:
        return "代理端口不符"
    if d["http"] != 200:
        return f"HTTP {d['http']}"
    return "下载字节数不符" if d["total"] > 0 else "耗时无效"


def chart_ticks(peak):
    # Whole milliseconds keep sub-4 ms traces from producing duplicate tick labels.
    target = max(1, peak / 4)
    unit = 10 ** math.floor(math.log10(target))
    step = next(int(n * unit) for n in (1, 2, 2.5, 4, 5, 10) if int(n * unit) >= target)
    return [step * i for i in range(5)]


def local_status(cfg):
    try:
        listener = get_listener(cfg)
        client = f"{listener[0]}  ·  PID {listener[1]}" if listener else "未监听"
        state = f"{cfg.proxy_url()}   ·   {client}"
    except (ListenerError, OSError, subprocess.SubprocessError):
        listener = None
        state = "本地端口归属未通过检查"
        if cfg.mode != "Ssh" and not cfg.client_path:
            state = "需通过 --client-path 指定代理程序以核对归属"
    source = None
    try:
        if listener and cfg.mode == "Ssh":
            source = ssh_source(listener[1], cfg.ssh_port)
            nic = nic_for_ip(source) if source else None
        else:
            nic = nic_for_ip(local_ip_toward(cfg.server, cfg.ssh_port))
    except (OSError, subprocess.SubprocessError):
        nic = None
    return listener, state, nic, source


PROMPT = "点击核对出口，通过本地代理检测公网地址。"


class Panel:
    def __init__(self, cfg, profile_name):
        self.cfg = cfg
        self.tick = 0
        self.history = deque(maxlen=60)
        self.pending = deque()
        self.pool = ThreadPoolExecutor(max_workers=6)
        self.closed = Event()
        self.listener = self.nic = self.source = self.last_read = None
        self.testing = False
        self.download_mb = 0
        self.received = None
        self.refreshing = False

        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("panel.css")))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        root = self.root = Gtk.Window(title=f"VPS Link  ·  {profile_name}")
        root.set_name("vps")
        root.set_position(Gtk.WindowPosition.CENTER)
        root.set_resizable(False)
        root.connect("destroy", self._close)
        icon = str(Path(__file__).with_name("panel-icon.png"))
        root.set_icon_from_file(icon)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.add(self.box)

        # Panel.ps1 uses a 476 x 410 client at 96 DPI. GTK scales logical pixels per monitor.
        self.scale = max(1, root.get_screen().get_resolution() / 96)
        px = self._px
        self.box.set_size_request(px(436), -1)
        self.box.set_margin_start(px(20))
        self.box.set_margin_end(px(20))
        self.box.set_margin_top(px(9))
        self.box.set_margin_bottom(px(22))
        header = self._row(36, 0)
        file_icon = Gio.FileIcon.new(Gio.File.new_for_path(icon))
        logo = Gtk.Image.new_from_gicon(file_icon, Gtk.IconSize.LARGE_TOOLBAR)
        logo.set_pixel_size(px(24))
        header.pack_start(logo, False, False, 0)
        title = self._label(header, f"VPS Link  /  {cfg.server}", "title")
        title.set_tooltip_text(cfg.server)
        self.pin = Gtk.CheckButton.new_with_label("置顶")
        self.pin.connect("toggled", lambda pin: root.set_keep_above(pin.get_active()))
        header.pack_end(self.pin, False, False, 0)

        state = self._row(25, 0)
        self.dot = Gtk.Box(valign=Gtk.Align.CENTER)
        self.dot.set_name("dot")
        state.pack_start(self.dot, False, False, 0)
        self.state_label = self._label(state, "正在检查本地端口…", "muted")
        metrics = self._row(30, 8)
        metrics.set_homogeneous(True)
        metrics.set_spacing(px(28))
        self.rtt_label = self._label(metrics, "延迟   —", "metric")
        self.loss_label = self._label(metrics, "丢包   —", "metric")
        self.chart = Gtk.DrawingArea()
        self.chart.set_name("chart")
        self.chart.set_size_request(-1, px(116))
        self.chart.set_margin_top(px(10))
        self.chart.get_accessible().set_name("最近 60 次 ICMP 往返时间，红叉表示未回包")
        self.chart.connect("draw", self._draw_chart)
        self.box.pack_start(self.chart, False, False, 0)
        self.stats_label = self._label(self._row(25, 2), "最近 60 个样本   ·   直接 ICMP", "muted")
        self.network_label = self._label(self._row(26, 3), "本机网卡总速率   ·   等待采样")
        self.result_label = self._label(self._row(36, 10), PROMPT, "muted")
        buttons = self._row(38, 14)
        buttons.set_spacing(px(13))
        self.check_btn = Gtk.Button(label="核对出口")
        self.speed_btn = Gtk.Button(label="测速 10 MB")
        self.check_btn.set_size_request(px(200), -1)
        buttons.pack_start(self.check_btn, False, False, 0)
        buttons.pack_start(self.speed_btn, True, True, 0)
        for button, mb in ((self.check_btn, 0), (self.speed_btn, 10)):
            button.set_sensitive(False)
            button.connect("clicked", self._start_test, mb)

    def _px(self, size):
        return round(size * self.scale)

    def _row(self, height, gap):
        row = Gtk.Box(spacing=self._px(8))
        row.set_size_request(-1, self._px(height))
        row.set_margin_top(self._px(gap))
        self.box.pack_start(row, False, False, 0)
        return row

    @staticmethod
    def _label(row, text, style=None):
        label = Gtk.Label(label=text, xalign=0)
        if style:
            label.get_style_context().add_class(style)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_max_width_chars(1)  # Expand into the row without resizing the window on each sample.
        row.pack_start(label, True, True, 0)
        return label

    def _draw_chart(self, widget, cr):
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        ctx = widget.get_style_context()
        Gtk.render_background(ctx, cr, 0, 0, w, h)
        Gtk.render_frame(ctx, cr, 0, 0, w, h)
        ticks = chart_ticks(max((v for v in self.history if v is not None), default=0))
        text = widget.create_pango_layout(f"{ticks[-1]} ms")
        tw, th = text.get_pixel_size()
        left, right = tw + 17, w - 11
        top = max(12, th // 2 + 3)
        bottom = h - top
        cr.set_line_width(1)
        for tick in ticks:
            y = round(bottom - (bottom - top) * tick / ticks[-1])
            cr.set_source_rgb(0.94, 0.97, 1)  # AliceBlue
            cr.move_to(left, y + 0.5)
            cr.line_to(right, y + 0.5)
            cr.stroke()
            text.set_text(f"{tick} ms", -1)
            cr.set_source_rgb(0.32, 0.40, 0.51)
            cr.move_to(left - 7 - text.get_pixel_size()[0], y - th // 2)
            PangoCairo.show_layout(cr, text)
        cr.set_source_rgb(0.75, 0.81, 0.88)
        cr.move_to(left + 0.5, top)
        cr.line_to(left + 0.5, bottom + 0.5)
        cr.line_to(right, bottom + 0.5)
        cr.stroke()

        previous = None
        for i, ms in enumerate(self.history):
            x = left + i * (right - left) / max(1, len(self.history) - 1)
            if ms is None:
                cr.set_source_rgb(178/255, 34/255, 34/255)  # Firebrick
                cr.set_line_width(1.5)
                cr.move_to(x - 3, bottom - 3)
                cr.line_to(x + 3, bottom + 3)
                cr.move_to(x - 3, bottom + 3)
                cr.line_to(x + 3, bottom - 3)
                cr.stroke()
                previous = None
                continue
            y = bottom - (bottom - top) * ms / ticks[-1]
            cr.set_source_rgb(65/255, 105/255, 225/255)  # RoyalBlue
            if previous:
                cr.set_line_width(2)
                cr.move_to(*previous)
                cr.line_to(x, y)
                cr.stroke()
            cr.arc(x, y, 1.7, 0, math.tau)
            cr.fill()
            previous = x, y

    def _refresh(self):
        if not self.refreshing:
            self.refreshing = True
            future = self.pool.submit(local_status, self.cfg)
            future.add_done_callback(lambda f: GLib.idle_add(self._update_local, f))

    def _update_local(self, future):
        self.refreshing = False
        listener, state, self.nic, self.source = future.result()
        self.network_label.set_tooltip_text(f"{self.nic}  ·  包含该网卡所有流量" if self.nic else None)
        self.state_label.set_text(state)
        dot = self.dot.get_style_context()
        if listener:
            dot.add_class("live")
        else:
            dot.remove_class("live")
        if not self.testing:
            if listener != self.listener:
                self.result_label.set_tooltip_text(None)
            if not listener:
                self.result_label.set_text("未找到匹配的本地代理。")
            elif listener != self.listener:
                self.result_label.set_text(PROMPT)
        self.listener = listener
        self._buttons()
        self._network()

    def _buttons(self):
        ready = bool(self.listener) and not self.testing
        self.check_btn.set_sensitive(ready)
        self.speed_btn.set_sensitive(ready or bool(self.download_mb))

    def _progress(self, received):
        if received == 0:
            self.started = time.monotonic()
        self.received = received

    def _start_test(self, button, mb):
        if mb and self.download_mb:
            self.closed.set()
            return
        if self.testing or not self.listener:
            return
        self.closed.clear()
        self.download_mb = mb
        self.received = None
        self.testing = True
        if mb:
            self.speed_btn.set_label("取消测速")
        self._buttons()
        self.result_label.set_tooltip_text(None)
        self.result_label.set_text("正在核对代理出口…")
        listener = self.listener
        future = self.pool.submit(panel_test, self.cfg, mb, self.closed, listener, self._progress)
        future.add_done_callback(lambda f: GLib.idle_add(self._finish_test, f, mb, listener))

    def _finish_test(self, future, mb, listener):
        self.testing = False
        self.download_mb = 0
        self.speed_btn.set_label("测速 10 MB")
        self._buttons()
        try:
            data = future.result()
            if listener != self.listener or not data["exit_matched"]:
                raise RuntimeError("Proxy changed.")
            text = "出口匹配  ·  " + time.strftime("%H:%M:%S")
            if mb:
                d = data["download"]
                self.result_label.set_tooltip_text(
                    f"HTTP {d['http']}  ·  curl {d['code']}  ·  {d['size']:,} / {mb*1000000:,} 字节\n"
                    f"首字节 {d['first_byte']:.2f} 秒  ·  总耗时 {d['total']:.2f} 秒")
                if data["mbps"] is not None:
                    text += f"  ·  VPS 下载 {_fmt_mbps(data['mbps'])} Mbps"
                else:
                    text = (f"出口匹配  ·  {download_problem(d)}  ·  "
                            f"{d['size']/1000000:.2f}/{mb} MB  ·  {d['total']:.0f} s")
        except subprocess.TimeoutExpired:
            text = "出口匹配  ·  下载停滞" if self.received is not None else "出口检测超时"
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError, ListenerError):
            if self.closed.is_set():
                text = "已取消测速"
            elif self.received is not None:
                text = "下载异常或代理已变化，已丢弃结果。"
            else:
                text = "出口未确认或代理已变化，请重新检查。"
        self.result_label.set_text(text)
        self._refresh()

    def _network(self):
        try:
            if not self.nic:
                raise OSError("No interface")
            rx, tx = nic_counters(self.nic)
        except OSError:
            self.last_read = None
            self.network_label.set_text("网卡总速率   ·   暂不可用")
            return
        now = time.monotonic()
        if self.last_read:
            nic, at, old_rx, old_tx = self.last_read
            if nic == self.nic and rx >= old_rx and tx >= old_tx and now > at:
                k = 8 / 1_000_000 / (now - at)
                self.network_label.set_text(
                    f"网卡总速率   ·   下载 {(rx-old_rx)*k:,.2f}   ·   上传 {(tx-old_tx)*k:,.2f} Mbps")
            else:
                self.network_label.set_text("网卡总速率   ·   等待采样")
        self.last_read = self.nic, now, rx, tx

    def _drain_pings(self):
        while self.pending and self.pending[0].done():
            try:
                ms = self.pending.popleft().result()
            except (OSError, RuntimeError, subprocess.SubprocessError):
                self.rtt_label.set_text("延迟   —")
                self.loss_label.set_text("丢包   —")
                self.stats_label.set_text("ICMP 暂不可用，请检查 ping 命令和权限。")
                continue
            self.history.append(ms)
            count = len(self.history)
            dropped = self.history.count(None)
            replies = [v for v in self.history if v is not None]
            avg = f"{round(sum(replies) / len(replies))} ms" if replies else "—"
            self.rtt_label.set_text("延迟   超时" if ms is None else f"延迟   {ms} ms")
            self.loss_label.set_text(f"丢包   {_fmt_1dp(100 * dropped / count)}%")
            self.stats_label.set_text(
                f"ICMP   ·   最近 {count} 次   ·   平均 {avg}   ·   未回包 {dropped} 次")
        self.chart.queue_draw()

    def _tick(self):
        if self.testing and self.received is not None:
            elapsed = int(time.monotonic() - self.started)
            self.result_label.set_text(
                f"出口匹配  ·  已下载 {self.received/1000000:.2f}/{self.download_mb} MB  ·  {elapsed} s")
        if self.tick % 6 == 0:
            self._refresh()
        else:
            self._network()
        self.tick += 1
        job = self.pool.submit(ping_once, self.cfg.server, self.source)
        self.pending.append(job)
        job.add_done_callback(lambda f: GLib.idle_add(self._drain_pings))
        return True

    def _close(self, widget):
        self.closed.set()
        GLib.source_remove(self.timer)
        self.pool.shutdown(wait=False, cancel_futures=True)
        Gtk.main_quit()

    def run(self):
        self.root.show_all()
        self._tick()
        self.timer = GLib.timeout_add(1000, self._tick)
        Gtk.main()


def build_cfg(args):
    profile = args.profile
    alias = f"vps-link-{profile}" if profile else None
    ssh_config = args.ssh_config
    parsed = {}
    if ssh_config:
        parsed = parse_ssh_config(ssh_config, alias)
    server = args.server or parsed.get("hostname")
    if not server or server.startswith("-") or any(c.isspace() for c in server):
        raise ValueError("请用 --server 或 ssh_config 的 HostName 指定服务器地址。")
    ssh_port = args.ssh_port if args.ssh_port is not None else parsed.get("port")
    proxy_port = args.proxy_port if args.proxy_port is not None else parsed.get("proxy_port")
    if any(port is not None and not 1 <= port <= 65535 for port in (ssh_port, proxy_port)):
        raise ValueError("端口号应在 1 到 65535 之间。")
    return Cfg(
        server=server,
        ssh_port=ssh_port or 22,
        proxy_port=proxy_port or 11880,
        mode=args.mode,
        expected_exit=args.expected_exit,
        ssh_config_path=os.path.abspath(ssh_config) if ssh_config else None,
        host_alias=alias,
        client_path=args.client_path,
    )


def main(argv=None):
    ap = argparse.ArgumentParser(prog="panel.sh", description="VPS Link 监控面板（Linux · GTK 3）")
    ap.add_argument("--profile", default=None, help="profile 名（解析 ~/.local/share/vps-link/profiles/<名>/ssh_config）")
    ap.add_argument("--ssh-config", default=None, help="直接指定 ssh_config 路径")
    ap.add_argument("--server", default=None)
    ap.add_argument("--ssh-port", type=int, default=None)
    ap.add_argument("--proxy-port", type=int, default=None)
    ap.add_argument("--mode", choices=["Ssh", "Http", "Socks"], default="Ssh")
    ap.add_argument("--expected-exit", default=None)
    ap.add_argument("--client-path", default=None, help="已有 Http / Socks 代理的可执行文件路径")
    args = ap.parse_args(argv)

    if args.profile is not None and (not args.profile or "/" in args.profile or args.profile in (".", "..")):
        ap.error("配置名不能是路径。")
    if args.ssh_config is None and args.profile and args.mode == "Ssh":
        data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        args.ssh_config = os.path.join(data_home, "vps-link", "profiles", args.profile, "ssh_config")
    try:
        cfg = build_cfg(args)
    except (OSError, ValueError) as exc:
        ap.error(str(exc))
    if Gtk is None:
        print("缺少 GTK 3 绑定，请用 panel.sh 启动，检查 python3-gi、python3-gi-cairo、gir1.2-gtk-3.0。", file=sys.stderr)
        return 2
    if not Gtk.init_check()[0]:
        print("无法打开显示器，请在本机图形会话中启动面板。", file=sys.stderr)
        return 2
    Panel(cfg, args.profile or "default").run()
    return 0


if __name__ == "__main__":
    if Gtk is None and not os.path.samefile(sys.executable, "/usr/bin/python3"):
        os.execv("/usr/bin/python3", ["/usr/bin/python3", "-I", __file__, *sys.argv[1:]])
    sys.exit(main())
