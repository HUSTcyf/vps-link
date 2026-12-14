# 测量与排障

Linux 桌面使用 `sh ~/.agents/skills/vps-link/scripts/linux/panel.sh --profile home`。面板仅在点击时发起出口核对和下载。两平台的延迟、网卡速率和下载速率口径相同，命令行选项和网页测试示例仅适用于 Windows。

Windows 上先核对 `Status` 返回的配置、模式、监听端口和进程。`SystemHttpPointsHere` 只比对当前 Windows 用户的手动 HTTP 代理设置，不覆盖 PAC、独立应用参数和已有连接。`false` 在专用 SOCKS 模式下是正常结果。

```powershell
& $tool Status -ProfileName home
& $tool Watch -ProfileName home -Count 10
& $tool Test -ProfileName home -Sites Google,ChatGPT,HuggingFace -Rounds 3 -DownloadMB 10 | ConvertTo-Json -Depth 6
& $tool Monitor -ProfileName home
```

`Watch` 最多 3600 个样本，每次 ICMP 最多等待约 2 秒。`Monitor` 在本地桌面打开图形窗口。图中红色叉表示未回包，网卡总速率包含其他进程。面板只在点击时验证出口或下载测速文件。关闭窗口不会停止现有服务。

## 指标

| 字段 | 读法 |
|---|---|
| `ExitMatched` | 先通过已核对的本地端口访问 `api.ipify.org`，返回值与预期 IPv4 一致。仅代表该请求的出口。分流客户端可能为不同站点选择不同路径。 |
| `IcmpMs` | 本机直接到所选服务器的 ICMP 往返时间，空值表示未收到有效回包。ICMP 受限时仍可能正常浏览。 |
| `Result` / `Http` / `Curl` | 网页传输结果、HTTP 状态和 curl 退出码。脚本不加载浏览器 Cookie、不跟随跳转、不发送令牌。 |
| `FirstByteMs` / `TotalMs` | 每个 HTTPS 请求从启动至首字节和完整传输的耗时，单位毫秒。 |
| `Download.Mbps` | 通过同一代理请求 Cloudflare 的指定字节数，按字节数 × 8 ÷ 总秒数 ÷ 1,000,000 计算。超时、长度不符或非 200 时为空。 |

`-Rounds` 可设 1–5，仅重复网页请求。`-DownloadMB` 可设 0、1、10 或 50，每次命令最多下载一份测速文件。普通网页本身也会消耗流量。`-Sites @()` 可跳过网页探测，只检查出口或下载。可选站点为 Google、ChatGPT、Gemini、GitHub、HuggingFace、OpenAI、YouTube、DeepSeek。只在用户要求的范围内测试，多轮可报告中位数和成功次数。

## 按阶段排查

| 现象 | 下一步 |
|---|---|
| SSH 指纹变化 | 暂停登录，从独立控制台复核。勿关闭主机密钥检查。 |
| SSH 认证失败 | 核对本机账号、认证方式和密钥权限。Windows 会拒绝对其他用户过度开放的私钥。不要自动重试或调整非本工具管理的文件权限。 |
| 已登录但无法建立监听 | 检查本地端口冲突和服务端是否允许转发。不要停止其他进程、修改 SSH 端口或防火墙。 |
| 出口未匹配 | 确认监听进程、代理协议、预期公网出口和 ipify 可达性。脚本不会退回直连。 |
| 出口匹配但下载未完成 | 出口核对和下载是两次 HTTPS 请求。先看下载的 HTTP 状态、curl 退出码和实收字节数。HTTP 200 仍可能中途超时（curl 28）或传输不完整（curl 18）。Linux 面板可悬停查看详情，慢速下载可继续。Windows 测速仍有 40 秒总时限。 |
| mixed 延迟低但下载慢 | `urltest` 比较小请求的延迟。分别固定出站，在相同出口、站点和下载量下复测，再单独验证自动选择。参见 [Linux 双线路验收](linux/sing-box.md)。 |
| 401 / 403 / 429 | 分别观察是否缺少认证、请求被拒或受限。单次拒绝不足以判断为验证码、封号或 IP 信誉问题。 |
| 200 但客户端不可用 | 区分公开页面、已登录会话、长连接和应用代理设置。Linux 上的 Codex 可按[端到端验证步骤](linux/setup.md#codex-cli)检查 CONNECT、共享进程和 SSH 路由。 |
| 关闭代理软件后断网 | 检查 Windows 代理开关和当前监听进程。仅存有端口地址不能说明系统代理已启用。 |

参考 [curl 传输指标](https://curl.se/docs/manpage.html#-w) 和 [Windows OpenSSH 密钥管理](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement)。
