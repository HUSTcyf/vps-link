---
name: vps-link
description: Manage a Windows user's own VPS connection from local credential setup and SSH host verification to loopback SOCKS forwarding, exit IP checks, latency, download tests and live monitoring. Also use for an existing local HTTP or SOCKS proxy, including sing-box. 适用于 Windows VPS 账密配置、SSH 连接、出口核验、测速与监控。
---

# VPS Link

Use 64-bit Windows PowerShell 5.1. Resolve `scripts/vps-link.ps1` relative to this file. Set `$tool` to its absolute path. Set `$profileName` to the requested profile name, defaulting to `default`. Run only the steps needed for the request.

## Choose the path

- If the user just wants status or speed, start with `& $tool Status -ProfileName $profileName`. A missing profile is not evidence that a proxy is stopped. Check the exact local listener and owner before choosing a port. Never start a second client just to measure the first.
- For a new VPS, follow [SSH setup](references/setup.md). Accept only an authorized single server. Require an independently confirmed Ed25519 fingerprint before login. Treat a scan as an untrusted candidate. A changed key, authentication error or ambiguous process is a stop condition. Do not guess credentials, retry login automatically or disable verification.
- For an existing HTTP, mixed or SOCKS listener, follow [existing connections](references/setup.md#existing-connections). These profiles are read-only toward the client. Configuration, proxy subscriptions, keys and account data stay local.

## Protect accounts

Keep passwords, private keys, panel logins, sealed files and connection strings out of chat, tool arguments, reports and Git. Use the local interactive password prompt. Never inspect a secret file to prove a password was saved. Use status flags and the optional single `whoami` check. Control panel credentials are separate from SSH. Saving locally does not change any remote password.

## Connect and verify

Use `Start` only for an authorized SSH profile. Before `Stop`, establish that the user wants to disconnect that managed tunnel. Do not stop a foreign process, change Windows proxy settings, alter server services or create startup tasks as a side effect.

```powershell
& $tool Test -ProfileName $profileName -Sites Google,ChatGPT,GitHub -Rounds 1 | ConvertTo-Json -Depth 5
& $tool Watch -ProfileName $profileName -Count 10
```

Use `-DownloadMB 10` only for a requested bandwidth test. Use `Monitor` for the visible desktop panel. For privacy, disclose that exit checks contact ipify, site checks fetch public URLs without account credentials, and a download uses Cloudflare. See [measurement and troubleshooting](references/measure.md) for output fields and recovery.

Report the local port and transport, whether the exit matched, ICMP separately from HTTP, per-site responses and any failed or untested stages. Do not claim a successful login from a public HTTP response or attribute all applications to one proxy. Do not print the actual public IP unless requested.
