# Linux 使用 sing-box

适用于已有 mixed 客户端，或已经开通 Hysteria 2 和 VLESS Vision + REALITY 的个人 VPS。面板只检查已运行的客户端。下面的可选启动器只管理本机进程，不部署远端服务。

```text
Codex (HTTPS) / GTK panel
  +-- 127.0.0.1:11882  mixed -> URLTest
  |                              +-- Hysteria 2  (QUIC/UDP, TLS, h3)
  |                              +-- VLESS       (TCP, Vision, REALITY)
  +-- 127.0.0.1:11881  CONNECT -> 127.0.0.1:11880  SSH SOCKS5  (Codex)
  +-- 127.0.0.1:11880  SSH SOCKS5                            (panel)
```

图中端口用于演示。Codex 启动脚本使用 `home` 配置，SSH 备用适配器固定在 11881。详情见 [Codex CLI](setup.md#codex-cli)。

## 注册本机入口

1. 在 `${XDG_DATA_HOME:-$HOME/.local/share}/vps-link/profiles/home/` 保留原有的 `ssh_config`。脚本从 `Host vps-link-home` 读取 `HostName`，用它做 ICMP 和预期出口核对。只有 mixed 的用户也可以使用仅含下面两行的文件，将示例地址换成自己的服务器 IPv4。不要覆盖已有 SSH 配置。
2. 在同一目录新建 `mixed.json`。将示例路径改为本机客户端可执行文件的绝对路径，不能写 `~`、环境变量或启动脚本。目录权限建议为 700，文件为 600。凭据、订阅和整份客户端配置都不应写在这里。

```sshconfig
Host vps-link-home
    HostName 192.0.2.42
```

```json
{
  "port": 11882,
  "client_path": "/home/example/.local/bin/sing-box",
  "interface": "eth0"
}
```

| 字段 | 作用 |
|---|---|
| `port` | mixed 的本机端口，整数 1 到 65535。只接受单个 IPv4 回环监听。 |
| `client_path` | 通过 `ss` 和 `/proc/<pid>/exe` 核对实际进程。更换二进制后需重新核实。 |
| `interface` | 可选。用 `ip -br link` 确认实际网卡后填写。启动器将两种出站绑定到该接口，面板据此选源地址和网卡。外部客户端需要自行配置路由。省略时沿用系统选路，可能经过 TUN。 |

**已有客户端**直接进入[验收](#验收)。若它只支持 SOCKS5，请使用 [Linux 面板的显式参数](setup.md)，Codex 启动脚本需要 HTTP CONNECT。

## 可选的密钥环启动器

适用条件为同一 IPv4、同一个服务端端口号分别提供 UDP 和 TCP 两种协议，并且本机入口空闲。例子中的 `9443` 要替换为服务提供方确认的端口。请勿把 SSH 端口当作双线路端口。

- 从 [sing-box 官方发布页](https://github.com/SagerNet/sing-box/releases) 获取适合系统架构、支持 QUIC 和 uTLS 的版本，核对发布的 SHA-256。本流程在 Linux amd64 的 [1.14.9](https://github.com/SagerNet/sing-box/releases/tag/v1.14.9) 上验证。让 `~/.local/bin/sing-box` 指向已核对的程序，并与 `client_path` 指向同一文件。
- 系统 Python 需要 `python3-secretstorage` 和已解锁的桌面 Secret Service。只在自己的可信终端使用 `store`。依次输入 Hysteria 2 密码、服务器名、[证书公钥 SHA-256](https://sing-box.sagernet.org/configuration/shared/tls/)（SPKI 的 Base64）、VLESS UUID、REALITY 服务器名、公钥和 short ID。不要输入服务器私钥。已有密钥环记录时跳过 `store`。

```sh
cd "$HOME/.agents/skills/vps-link/scripts/linux"
~/.local/bin/sing-box version
ss -ltnp 'sport = :11882'
/usr/bin/python3 -IB sing_box.py store --profile home --server-port 9443
/usr/bin/python3 -IB sing_box.py check --profile home --server-port 9443
```

保存前会运行 `sing-box check`，拒绝覆盖已有记录。凭据按配置名保存在桌面密钥环，并核对服务器地址。启动时通过标准输入传递生成的配置，不写入磁盘、命令行或环境变量。校验通过只证明配置可解析。需要实际连接且端口空闲时，前台运行以下命令。

```sh
cd "$HOME/.agents/skills/vps-link/scripts/linux"
/usr/bin/python3 -IB sing_box.py run --profile home --server-port 9443
```

[URLTest](https://sing-box.sagernet.org/en/docs/configuration/outbound/urltest/) 的检测地址为 `https://www.google.com/generate_204`，间隔设为 30 秒。切换时保留已建立的连接。两条线路都不可用时没有直连出站。每次探测会产生少量外部流量。

### 需要随图形会话启动时

先退出前台实例，确认端口已释放。仅在希望由 systemd 管理该客户端时，将以下内容保存为 `~/.config/systemd/user/vps-link-sing-box-home.service`。同步修改端口和实际技能目录。若设置了自定义 `XDG_DATA_HOME`，请确认用户服务也能找到该目录。

```ini
[Unit]
Description=VPS Link home mixed proxy (sing-box)
After=network-online.target
PartOf=graphical-session.target

[Service]
Type=exec
ExecStart=/usr/bin/python3 -IB %h/.agents/skills/vps-link/scripts/linux/sing_box.py run --profile home --server-port 9443
NoNewPrivileges=yes
UMask=0077
LimitCORE=0
Restart=on-failure
RestartSec=10
StandardOutput=null
StandardError=null

[Install]
WantedBy=graphical-session.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now vps-link-sing-box-home.service
systemctl --user show -p ActiveState -p MainPID -p NRestarts vps-link-sing-box-home.service
```

服务关闭了原始日志。若启动失败，先在已解锁的桌面会话运行上述 `check`。检查密钥环条目是否唯一、地址或证书是否已变、程序路径和接口是否有效、端口是否有其他所有者。不要关闭 TLS 校验或输出凭据排障。

## 验收

```sh
cd "$HOME/.agents/skills/vps-link/scripts/linux"
sh panel.sh --profile home --mixed-url
sh panel.sh --profile home
```

- 有效监听时第一条命令输出 `http://127.0.0.1:11882`。没有监听时输出为空。监听归属不符、存在多个监听或配置格式错误时命令失败。面板会继续显示注册端口的状态。
- 在图形面板核对 PID，再点“核对出口”。经授权测速时点击“测速 10 MB”，悬停查看 HTTP 状态、curl 退出码、实收字节和耗时。出口通过 ipify 检查，Cloudflare 下载需完整收到 10,000,000 字节。若出口与接入地址不同，使用已独立确认的 `--expected-exit`。详见[指标及排障](../measure.md)。
- 在另一终端运行下列命令。先看 WebSocket 101，再确认一次真实模型返回。最后一条会使用已登录账号和额度，仅在需要验证模型时执行。检查继承的 `NO_PROXY` 是否排除了目标域名，结合请求期间的 `ss -ntp` 和 `ss -uap` 核对 Codex 的实际对端、客户端及其出站网卡。已有会话可能保留旧环境。

```sh
cli="$HOME/.agents/skills/vps-link/scripts/linux/codex-vps.sh"
"$cli" doctor --network-only --summary --ascii --no-color
"$cli" exec --ephemeral --skip-git-repo-check -s read-only --json \
  'Do not use tools. Reply only with LINK_OK.'
```

端口可用、出口匹配都不能证明自动模式选择了哪条线路。要比较线路，使用能单独指定出站的测试入口，依次固定 Hysteria 2 和 VLESS，再测自动模式。保持目标、出口、下载量和计量方法一致，分开记录 HTTPS 延迟、整段吞吐和模型响应。短请求延迟低的线路可能下载很慢。自动切换不会迁移已经开始的下载。

## 回退到 SSH

先按 [SSH 备用通道](setup.md#codex-cli) 确认 11880 和 11881 正常。以下操作只影响本次调用。

```sh
cd "$HOME/.agents/skills/vps-link/scripts/linux"
VPS_LINK_USE_SSH=1 ./codex-vps.sh doctor --network-only --summary --ascii --no-color
sh panel.sh --profile home --mode Ssh
```

未注册 mixed 时启动器沿用 SSH。已注册但端口空闲时会提示本次改用 SSH。若端口归属异常或注册文件无效，启动器停止。若客户端仍在监听但出站故障，可用 `VPS_LINK_USE_SSH=1` 显式选 SSH。

长期回退时，先把该配置的 `mixed.json` 移出配置目录，再重新打开需要切换的面板和 Codex 会话。仅在确认不再有连接需要它、且该用户服务由自己管理时，执行 `systemctl --user disable --now vps-link-sing-box-home.service`。这不会删除密钥环记录。换密钥前先确认安全来源和恢复方法，在桌面密钥环管理器中只处理对应配置的条目。
