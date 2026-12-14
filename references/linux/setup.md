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
- 每秒向配置的服务器直接发送一次 ICMP，保留最近 60 个样本。红叉表示未回包。每 6 秒通过 `ss` 和 `/proc` 核对监听进程及路由网卡。绿点表示本地监听归属已确认。网卡总速率包含其他进程的流量。
- 只有点击“核对出口”或“测速 10 MB”才会通过代理访问 ipify。测速还会在出口匹配并复查监听后通过代理请求 Cloudflare 的 10,000,000 字节。若公网出口与服务器地址不同，用 `--expected-exit` 指定经确认的出口。关闭面板不启动或停止隧道，也不修改 systemd 服务。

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
