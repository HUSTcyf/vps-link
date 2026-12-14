# Linux 专属配置（与 Windows 原版区分）

> 平台门槛：本文件仅用于 **Linux 本机**，使用系统原生 OpenSSH（`ssh` / `ssh-keyscan` / `ssh-keygen`）。
> `scripts/windows/*.ps1` 是 Windows PowerShell 5.1 专用脚本（硬检查 `powershell.exe`、
> `%LOCALAPPDATA%`、`ssh.exe`、DPAPI），**在 Linux 上不要运行**。
> Windows 机器继续走 [Windows setup.md](../windows/setup.md) 的原版流程，两条路径互不混用。
> 本文件用于本机全局安装副本，Windows 面板和测量脚本沿用原版。

与 Windows 版相同的安全规则：

- 只配置自己管理、且允许 TCP 转发的单台 VPS；SSH 前必须独立核对 Ed25519 指纹；
- 扫描到的指纹只是**不可信候选**，绝不自动 `Trust`，核对不一致立即停止；
- 密码、私钥、面板账号绝不进入聊天、工具参数、命令行参数或 Git；
- **只配置时不要启动隧道**：没有用户明确要求时，不执行第 6 节的 `Start` 等价命令。

## 0. 前置检查（Init 之前）

```bash
command -v ssh ssh-keyscan ssh-keygen curl ss
ss -ltn 'sport = :11880'          # 本地转发端口必须空闲；被占用先查清所有者，不要抢占
```

## 1. Init 等价：建立一个 profile

每个 profile 存放在 `~/.local/share/vps-link/profiles/<配置名>/`（遵循
`XDG_DATA_HOME`，未设置时用 `~/.local/share`），含两个文件：

- `ssh_config`：该 profile 专属的 OpenSSH 配置（用 `ssh -F <此文件>` 调用）
- `known_hosts`：指纹钉扎文件（与系统 `~/.ssh/known_hosts` 分离）

```bash
PROFILE=home
SERVER=203.0.113.42            # 换成自己的 VPS IPv4（文档网段示例）
SSH_PORT=22
SSH_USER=admin
PROXY_PORT=11880
DIR="${XDG_DATA_HOME:-$HOME/.local/share}/vps-link/profiles/$PROFILE"
mkdir -p "$DIR"
chmod 700 "${XDG_DATA_HOME:-$HOME/.local/share}/vps-link" "$DIR"

cat > "$DIR/ssh_config" <<EOF
Host vps-link-$PROFILE
  HostName $SERVER
  Port $SSH_PORT
  User $SSH_USER
  # 密钥模式才加这一行（私钥路径，绝不写私钥内容）：
  # IdentityFile ~/.ssh/id_ed25519
  # IdentitiesOnly yes
  UserKnownHostsFile $DIR/known_hosts
  StrictHostKeyChecking yes
  GlobalKnownHostsFile /dev/null
  DynamicForward 127.0.0.1:$PROXY_PORT
EOF
chmod 600 "$DIR/ssh_config"
```

面板读取与配置名匹配的 `Host vps-link-<配置名>` 块，支持一个本地回环 `DynamicForward`，不执行 `Include` 或 `Match`。登录检查用 `ClearAllForwardings=yes` 跳过转发，建立隧道时才开启监听。

## 2. Fingerprint：扫描候选指纹（未验证）

```bash
ssh-keyscan -t ed25519 -p "$SSH_PORT" "$SERVER" > "$DIR/candidate.pub" 2>/dev/null
ssh-keygen -lf "$DIR/candidate.pub"    # 这是不可信候选，不要直接钉扎
```

然后用户在**主机商独立控制台**执行
`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`，
把完整 SHA256 指纹与候选逐字比对。不一致、无法独立核对时停在此步。

## 3. Trust 等价：钉扎已核实的主机密钥

仅当用户确认候选与独立控制台指纹**完全一致**后执行：

```bash
cp "$DIR/candidate.pub" "$DIR/known_hosts"
chmod 600 "$DIR/known_hosts"
```

若扫描不兼容，用户也可把独立控制台里核实过的 Ed25519 **公钥行**
（`/etc/ssh/ssh_host_ed25519_key.pub` 的内容）交给配置流程写入 `known_hosts`；
只接受公钥，绝不接受任何私钥内容。

## 4. 认证方式（Linux 与 Windows 版的关键差异）

Windows 版用 DPAPI 保存密码。Linux 版的等价物是桌面钥匙环
（GNOME Keyring / Secret Service，`libsecret`）：密码由用户会话钥匙环加密保管，
**profile 文件里绝不保存密码**，只保存引用属性（`service`/`server`/`user`）：

- **密钥模式（推荐）**：私钥事先已由用户授权到服务器；带口令的私钥由用户在
  自己的终端用 `ssh-agent` / `ssh-add` 解锁。脚本不复制私钥、不改 `authorized_keys`。
  第 1 节中取消 `IdentityFile`、`IdentitiesOnly` 两行注释即可。
- **密码模式 A：钥匙环**。以下辅助脚本由本机单独配置，技能仓库不提供。仅当配置目录内已有可信的脚本时，用户在**自己的终端**运行 profile 目录下的
  `store_password.py`（`getpass` 隐藏输入、二次确认），经 `secretstorage` 存入
  默认钥匙环；登录时用 `SSH_ASKPASS_REQUIRE=force` + 同目录 `askpass.py`
  从钥匙环取密码喂给 OpenSSH（需 OpenSSH ≥ 8.4）。密码不进 profile 文件、
  不进聊天和工具参数，命令行里只有脚本路径：

  ```bash
  DIR="${XDG_DATA_HOME:-$HOME/.local/share}/vps-link/profiles/$PROFILE"
  python3 "$DIR/store_password.py"     # 用户本机终端执行，输入不回显
  SSH_ASKPASS_REQUIRE=force SSH_ASKPASS="$DIR/askpass.py" \
    ssh -o ClearAllForwardings=yes -F "$DIR/ssh_config" "vps-link-$PROFILE" whoami
  ```

- **密码模式 B：交互输入**：不用钥匙环时，用户在自己的终端运行 `ssh`，
  在密码提示处直接输入；不经过 Agent、不进工具参数。不要用 `sshpass`
  把密码放进进程参数；需要无人值守时用模式 A 或改走密钥模式。

## 5. Check 等价：一次登录核验（不是 Start）

```bash
ssh -o ClearAllForwardings=yes -F "$DIR/ssh_config" "vps-link-$PROFILE" whoami
```

只执行这一条 `whoami` 验证认证。失败立即停止：密码错误、键盘策略拒绝与
连接超时是不同故障，不要自动换其他凭据重试，不要关闭主机密钥验证。

## 6. Start / Stop 等价（仅用户明确要求连接时执行）

配置阶段**禁止**执行本节。用户明确要求建立通道时：

```bash
# Start：在用户自己的终端/tmux 里前台运行，Ctrl-C 即停止
ssh -N -F "$DIR/ssh_config" "vps-link-$PROFILE"
```

通道只监听 `127.0.0.1:PROXY_PORT`（SOCKS5）。需要后台PID文件管理时，
先核对 PID 对应命令确实引用该 profile 的 `ssh_config`，再只停止那一个进程：

```bash
kill "$(cat "$DIR/tunnel.pid")"   # 仅当核对过命令行包含本 profile 配置时
```

不要用 `pkill ssh` 这类宽泛方式误杀其他 SSH 连接，不要改系统代理。

### 开机自启（systemd 用户服务，仅用户明确要求时）

用用户级 service 托管隧道，断线自动重连；不要用 `sudo` 系统服务跑隧道
（私钥和钥匙环属于用户会话）：

```ini
# ~/.config/systemd/user/vps-link-<配置名>.service
[Unit]
Description=VPS Link tunnel <配置名>
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/ssh -N -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -F /home/<用户>/.local/share/vps-link/profiles/<配置名>/ssh_config vps-link-<配置名>
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now vps-link-<配置名>.service
sudo loginctl enable-linger <用户>   # 可选：开机未登录时也启动；不需要交互授权时直接执行
systemctl --user stop vps-link-<配置名>.service   # 手动停（停用自启再 disable）
```

### 监控面板（Linux）

在本机桌面用以下命令打开监控窗口。脚本可从任意工作目录启动，使用 `/usr/bin/python3` 和系统 GTK 3，不依赖当前 Conda 环境。

```sh
sh ~/.agents/skills/vps-link/scripts/linux/panel.sh --profile home
```

- 无参数启动优先读取 `default/ssh_config`，没有该文件时读取 `home/ssh_config`。显式指定的配置缺失时直接报错。用 `--help` 查看可用参数。
- 需要 Python 3.9+、PyGObject、GTK 3、Cairo、`ss`、`ip`、`ping` 和 `curl`。Ubuntu 对应软件包为 `python3-gi`、`python3-gi-cairo`、`gir1.2-gtk-3.0`、`iproute2`、`iputils-ping` 和 `curl`。建议使用 Noto Sans CJK SC 显示中文。
- 窗口沿用 Windows 版的布局和配色，默认客户区 476×410，图表 436×116。GTK 处理桌面缩放、原生控件和置顶，标题栏由桌面环境绘制。
- 每秒向配置的服务器发送一次 ICMP，保留最近 60 个样本。红叉表示未回包。每 6 秒通过 `ss` 和 `/proc` 核对监听进程。绿点表示本地监听归属已确认。找到 SSH 已建立连接的唯一 IPv4 源地址后，面板按它选择网卡和 ICMP 源地址，避免默认路由经过 TUN 时选错网卡。网卡总速率包含其他进程的流量。
- 只有点击“核对出口”或“测速 10 MB”才会通过代理访问 ipify。测速还会在出口匹配并复查监听后通过代理请求 Cloudflare 的 10,000,000 字节。若公网出口与服务器地址不同，用 `--expected-exit` 指定经确认的出口。关闭面板不启动或停止隧道，也不修改 systemd 服务。
- 测速时可查看接收进度和耗时，点击“取消测速”可中止当前请求。连接超时为 6 秒，出口检查限时 12 秒。下载阶段允许慢速传输超过 40 秒。curl 检测到速率连续 40 秒低于 1 字节/秒时会中止。若 curl 一直没有返回，面板在连续 60 秒未收到数据后结束该请求。只有完整下载且通过代理校验才显示 Mbps。
- 将鼠标悬停在网卡总速率上可查看网卡名，悬停在测速结果上可查看 HTTP 状态、curl 退出码、字节数、首字节时间和总耗时。

### Codex CLI

当 `curl --socks5-hostname` 成功、Codex 却连不上时，先核对本地代理协议。Linux 版 Codex CLI 0.177.4 实测有部分请求发出 HTTP CONNECT。OpenSSH 的 `DynamicForward` 只接受 SOCKS 握手。可在本机增加一层转换，无需改动 VPS。

```text
Codex -> 127.0.0.1:11881 (CONNECT) -> 127.0.0.1:11880 (SOCKS5)
      -> SSH -> VPS -> OpenAI (TLS, TCP 443)
```

这里的 `http://127.0.0.1:11881` 指本机代理协议，目标网址仍用 `https://`。SSH 即使监听在 443 端口也使用 SSH 协议。仅凭明文 HTTP 请求失败，无法判定 VPS 限制了哪些端口。

#### 接入已有隧道

先确认第 6 节的 `home` 隧道已启动且 11881 空闲。在一个终端运行以下命令。适配器使用 Python 3.9+、`ss` 和 `/proc`，无须图形会话。

```sh
cd ~/.agents/skills/vps-link
/usr/bin/python3 -BEsS scripts/linux/connect_proxy.py --profile home
```

适配器只监听 IPv4 回环，接受 `CONNECT 主机名:443`，由 SSH 远端解析目标域名，原样传递 TLS 数据。其他方法或端口返回 403。每次连接先核对 SSH 进程、配置文件路径和别名。归属不符、隧道缺失或 SOCKS 握手失败时返回 502。

在另一个终端运行以下检查。启动脚本适用于安装在 `~/.codex/packages/standalone/current/bin/codex` 且支持 `--no-daemon` 的 CLI。它只调整本次进程及其子进程的代理变量，普通调用会跳过可能仍使用旧代理的共享服务。已打开的会话保留原环境，可用脚本的 `resume` 重新进入。

```sh
cli="$HOME/.agents/skills/vps-link/scripts/linux/codex-vps.sh"
curl -q -sSI --max-time 15 --noproxy '' --proxy http://127.0.0.1:11881 \
  -o /dev/null -w 'CONNECT=%{http_connect} HTTPS=%{http_code} TLS=%{ssl_verify_result}\n' https://chatgpt.com/
"$cli" doctor --network-only --summary --ascii --no-color
```

真实调用使用已登录账号并消耗额度。需要验证时，在空目录用一次性短码核对回复和退出状态。

```sh
code="OK_$(/usr/bin/python3 -c 'import secrets; print(secrets.token_hex(6))')"
printf 'Expected %s\n' "$code"
"$cli" exec --ephemeral --skip-git-repo-check -s read-only --json \
  "Do not use tools. Reply with exactly $code"
```

| 检查 | 可据此确认 |
|---|---|
| `CONNECT=200 HTTPS=200 TLS=0` 且 curl 退出码为 0 | 代理建链、公开页面和证书校验正常 |
| `doctor` 中 WebSocket 返回 101 | WebSocket 握手成功 |
| `agent_message` 与短码一致、出现 `turn.completed`、退出码为 0 | 一次已登录的模型请求完成。模型列表刷新超时应另行记录 |

#### 证明连接不依赖 mihomo

1. 先准备独立于当前网络会话的本机恢复方式，记下原进程、节点和路由。停用代理会影响其他应用，须经用户明确授权。若只改环境变量，TUN 仍可能转发 SSH 流量。
2. 等待原进程真正退出。核查实际监听端口、TUN 和 IPv4/IPv6 策略路由均已撤除。用 `ss -ltnp`、`ip link show type tun`、`ip rule`、`ip -6 rule` 检查。发送停止信号后，旧进程可能继续监听一段时间。
3. 在停用期间重新建立 SSH 隧道，核对新 PID 和监听归属。用 `ip route get <VPS地址> from <SSH源地址>` 核对实际出接口。在同一停用窗口完成以上三项检查。请求进行时用 `ss -ntp` 核对 Codex 到 11881、适配器到 11880 以及 SSH 到 VPS 的连接。结束时再次确认隔离状态。
4. 临时测试结束后恢复原客户端，核对新进程、节点、TUN、路由及 HTTPS 请求。旧 PID 尚在退出时的端口响应不能证明恢复成功。

#### 与用户级 systemd 服务联动

仅在需要常驻时配置。下面示例配合第 6 节的 `vps-link-home.service`，将适配器保存为 `~/.config/systemd/user/vps-link-connect-home.service`。先退出前台适配器，避免端口冲突。

```ini
[Unit]
Description=VPS Link local HTTPS CONNECT adapter for home
PartOf=vps-link-home.service
After=vps-link-home.service

[Service]
ExecStart=/usr/bin/python3 -BEsS %h/.agents/skills/vps-link/scripts/linux/connect_proxy.py --profile home --port 11881
NoNewPrivileges=yes
Restart=on-failure
RestartSec=3

[Install]
WantedBy=vps-link-home.service
```

在已有隧道服务的 `[Unit]` 加入 `Wants=vps-link-connect-home.service`，执行 `systemctl --user daemon-reload`。隧道已运行时可单独启动适配器，之后随隧道启停。若 SSH 被 TUN 接管，可按实际网卡在 SSH 参数中加入 `-4 -B <物理网卡> -o ExitOnForwardFailure=yes -o ConnectTimeout=15`。换网卡后需重新检查源地址和路由。

直接执行启动脚本即可使用。若已将 `~/.local/bin/codex` 从原版 CLI 的符号链接改指该脚本，更新 CLI 后应复查链接。卸载技能前先把链接恢复到原版 CLI，移除新增的服务依赖和网卡绑定，停止并删除适配器服务，再执行 `systemctl --user daemon-reload`。

## 7. 已有代理（只读注册，Linux）

本机已有 mihomo / sing-box 等客户端并在运行 mixed 或 SOCKS5 端口时，
不需要上面的 SSH 配置。等价于 Windows 版“现有连接”流程：

1. `ss -ltnp` 确认端口与所有者进程、完整路径；
2. 只记录「端口 + 已核实的可执行路径 + 期望出口」到该 profile 目录备查，
   不修改客户端配置、不重启它；
3. 用户要求测速/核验时再用 `curl --socks5-hostname 127.0.0.1:<端口>`
   （或 `--proxy http://127.0.0.1:<端口>`）访问出口校验与目标站点。

已有代理可直接打开面板。将以下示例的文档地址、端口和可执行路径换成本机已核实的值，SOCKS5 客户端选择 `--mode Socks`。缺少 `--client-path` 或归属不符时，面板禁用两个代理测试按钮。

```sh
sh ~/.agents/skills/vps-link/scripts/linux/panel.sh --mode Http --server 203.0.113.42 \
  --proxy-port 11880 --client-path /usr/bin/sing-box --expected-exit 203.0.113.42
```

## 8. Windows 与 Linux 路径对照

| 项 | Windows 原版 | Linux 专属（本文件） |
|---|---|---|
| 执行环境 | Windows PowerShell 5.1 + `scripts/windows/*.ps1` | 原生 `ssh`/`ssh-keyscan`，不运行 `.ps1` |
| profile 存放 | `%LOCALAPPDATA%\VpsLink\profiles\<配置名>` | `~/.local/share/vps-link/profiles/<配置名>` |
| 密码保存 | DPAPI 加密 | 钥匙环加密（Secret Service）或终端交互输入；profile 不落盘密码 |
| 主机指纹钉扎 | profile 内 pin 文件 | profile 内 `known_hosts`，`StrictHostKeyChecking yes` |
| 退役 profile | 停隧道后删该 profile 文件夹 | 停隧道后删该 profile 文件夹 |

删掉技能目录本身不会动已有 profile 和正在运行的隧道；退役时只删对应
profile 文件夹。
