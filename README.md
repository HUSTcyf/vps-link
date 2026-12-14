# VPS Link

一份给 **Codex 和 OpenCode** 共用的跨平台技能。从拿到 Linux VPS 的 SSH 账号开始，核对服务器身份，在本机保存密码或指定私钥，建立本地 SOCKS5 通道，再测出口、延迟和下载速度。已经有 sing-box 等客户端时，可直接检查现有端口。

| 你现在有什么 | 选择 | 会做什么 |
|---|---|---|
| 一台允许 SSH 转发的 VPS | `Ssh` | 本机 OpenSSH 建立仅监听 `127.0.0.1` 的 SOCKS5 通道 |
| 运行中的 HTTP 或 mixed 代理 | `Http` | 核对进程、端口与出口，用 HTTP CONNECT 测速 |
| 运行中的 SOCKS5 代理 | `Socks` | 经 SOCKS5 远端解析域名，核对出口和速度 |

SSH 转发和检查现有客户端都无需在 VPS 安装新服务。面板不会改系统代理、注册开机任务、关闭外部客户端或修改远端账号。Linux 还可选用密钥环启动器，连接已配置好的 sing-box 双线路。

## Linux 快速使用

已安装技能时跳过克隆。下面使用当前用户的全局目录。

```sh
git clone https://github.com/HUSTcyf/vps-link.git "$HOME/.agents/skills/vps-link"
```

在本机图形会话中打开现有 `home` 配置的面板。

```sh
sh ~/.agents/skills/vps-link/scripts/linux/panel.sh --profile home
```

省略参数时优先使用 `default`，找不到该配置时使用 `home`。启动脚本选用系统 Python 和 GTK 3，显示最近 60 次 ICMP、监听进程及网卡总速率。点击“核对出口”会通过代理访问 ipify。“测速 10 MB”先核对出口，再从 Cloudflare 下载。支持查看进度、取消和悬停查看传输详情。关闭窗口不影响隧道。

| 任务 | 入口 |
|---|---|
| 配置 SSH 或检查现有代理 | [Linux 配置](references/linux/setup.md) |
| 接入已有 mixed 端口，或用密钥环启动 Hysteria 2 和 VLESS Vision + REALITY | [sing-box 接入与验收](references/linux/sing-box.md) |
| 让 Codex 通过本地代理连接并验证模型响应 | [Codex CLI](references/linux/setup.md#codex-cli) |

同一配置可同时保留 SSH 和 mixed。注册 `mixed.json` 后，面板和 `codex-vps.sh` 优先使用已核实的 mixed 客户端。用 `panel.sh --profile home --mode Ssh` 查看 SSH，用 `VPS_LINK_USE_SSH=1` 让启动器单次改走 SSH 的 CONNECT 适配器。

## Windows 安装

在希望使用技能的**项目根目录**打开 Windows PowerShell，执行以下命令。

```powershell
git clone https://github.com/HUSTcyf/vps-link.git .agents/skills/vps-link
```

如果希望在所有项目使用，改为全局安装。两种位置选一种即可。

```powershell
git clone https://github.com/HUSTcyf/vps-link.git "$HOME\.agents\skills\vps-link"
```

重新打开会话。在 Codex 中输入 `$vps-link`，在 OpenCode 中按名称调用 `vps-link`。以下两种说法都可用于发起任务。

> 使用 vps-link 检查 home 的现有通道。核对出口后测 Google 和 ChatGPT，下载 10 MB。不要改系统代理。

> 使用 vps-link 配置一台我管理的 VPS。先指导我核对指纹，密码由我在本机输入。确认登录后建立本地通道。

目录发现规则见 [Codex Skills](https://learn.chatgpt.com/docs/build-skills) 和 [OpenCode Skills](https://opencode.ai/docs/skills/)。技能可以在两端加载，Windows 脚本面向 **Windows 10/11 x64、Windows PowerShell 5.1**，使用系统的 curl.exe、.NET Framework 和网络接口。SSH 模式还需要 Windows OpenSSH 客户端。使用系统允许的脚本执行策略。

## Windows 命令行

下面按项目级安装演示。全局安装时将第一行改为 `$tool = "$HOME\.agents\skills\vps-link\scripts\windows\vps-link.ps1"`。示例地址属于文档专用网段，请替换成自己的服务器 IPv4。

```powershell
$tool = (Resolve-Path .\.agents\skills\vps-link\scripts\windows\vps-link.ps1).Path
& $tool Init -ProfileName home -Server 192.0.2.42 -User admin -ProxyPort 11880
& $tool Fingerprint -ProfileName home
```

在主机商的独立控制台用 `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` 核对指纹。核对成功后，在本机继续。

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $verified = Read-Host '输入从主机商控制台核实的完整 SHA256 指纹'
    & $tool Trust -ProfileName home -Fingerprint $verified
    & $tool SetPassword -ProfileName home
    & $tool Check -ProfileName home | Format-List
    & $tool Start -ProfileName home | Format-List
    & $tool Test -ProfileName home -DownloadMB 10 | ConvertTo-Json -Depth 5
    & $tool Monitor -ProfileName home
}
```

`Check` 只运行一次 `whoami`。`Start` 只启动该配置的隧道。要让某个应用走此通道，在支持 SOCKS5 的应用内选择 `socks5h://127.0.0.1:11880`。退出监控窗口会保留隧道。需要断开时运行 `& $tool Stop -ProfileName home`。

**已有代理的用户**请直接使用 [现有连接](references/windows/setup.md#existing-connections) 的流程，跳过 SSH 账号设置。私钥、独立控制台账号、首次信任和更新本机密码见 [配置说明](references/windows/setup.md)。

## 读懂结果

- `Status` 检查本机端口和所有者。`Test` 会先通过指定代理请求 ipify，出口不一致时立即停止后续网页测试。
- `Watch` 在终端输出有限次数的 ICMP 采样。`Monitor` 打开 Windows 桌面面板，显示最近 60 个样本、丢包、活动网卡的**总速率**，可手动复查出口或下载 10 MB。
- 测速文件由 Cloudflare 提供，按完整下载耗时计算 Mbps。常规 `Test` 默认不下载测速文件。命令行网页响应无法证明账号登录、模型生成或 WebSocket 长连接可用。详见 [指标及排障](references/measure.md)。

## 账号与隐私

**不要把主机商邮件、密码、私钥、订阅链接或真实配置提交到 Git 或粘贴到聊天。** 在私人终端输入密码。Linux 的配置默认位于 `~/.local/share/vps-link/profiles/<配置名>/`，不要在配置中保存密码。Windows 数据位于 `%LOCALAPPDATA%\VpsLink\profiles\<配置名>`。密码字段通过 Windows DPAPI 保护，IP、用户名、路径和主机公钥属于本机元数据，应保持私有。相同用户权限下运行的程序可能解密这些密码。

仓库只分发源码、技能描述、图标和测试。使用密码时，PowerShell 在用户配置目录按需编译一个辅助程序，配合 OpenSSH 的密码提示。私钥模式不需要这个程序。关于 Windows 密码保护和 SSH 动态转发，见 [Microsoft 文档](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/convertfrom-securestring?view=powershell-5.1) 和 [OpenSSH 手册](https://man.openbsd.org/ssh.1)。

## 离线自检

从源码目录运行 Linux 测试，使用临时配置、回环端口和模拟响应，不连接 VPS。

```sh
/usr/bin/python3 -B -m unittest discover -s tests/linux -v
```

Windows 自检使用 `.\tests\windows\Smoke.ps1`。两套测试均不读取真实账号或操作已有隧道。
