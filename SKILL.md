---
name: vps-link
description: Manage a personal VPS or an existing HTTP or SOCKS proxy on Linux or Windows. Use for SSH setup and host verification, loopback forwarding, exit checks, latency, bandwidth tests and the native VPS Link panel. 适用于 Linux 和 Windows 上的 VPS 连接、代理核验、测速和监控面板。
---

# VPS Link

Resolve scripts relative to this file. Choose the host platform first and run only the requested steps.

## Choose the path

- **Linux** — Follow [Linux setup](references/linux/setup.md) for OpenSSH profiles and existing clients. For status, check the exact loopback listener with `ss` and its owner via `/proc`. Run `sh scripts/linux/panel.sh --profile home` for the visible desktop panel. Substitute the requested profile. With no arguments it prefers `default`, then `home`. The panel never starts a tunnel. Do not run Windows scripts on Linux.
- **Linux mixed client** — See [sing-box setup](references/linux/sing-box.md). A registered `mixed.json` selects the existing client for that panel profile and for the `home` Codex launcher. Use `--mode Ssh` or `VPS_LINK_USE_SSH=1` to check the SSH path separately. Only start the optional keyring client when explicitly requested. Never infer the selected remote transport from a mixed listener or a latency test.
- **Windows** — Use 64-bit Windows PowerShell 5.1. Set `$tool` to the absolute path of `scripts/windows/vps-link.ps1`, and `$profileName` to the selected profile (default `default`). For status or speed, start with `& $tool Status -ProfileName $profileName`. See [SSH setup](references/windows/setup.md) or [existing clients](references/windows/setup.md#existing-connections).
- **Both** — A missing profile does not establish whether a listener is running. Check its port and owner before choosing a port. Existing clients are read-only. Never start a second client to measure the first. Keep configuration, proxy subscriptions, keys and account data local.
- For a new connection, accept only one authorized server. Treat a scan as an untrusted candidate. Require an independently confirmed Ed25519 fingerprint before login. Stop on a changed key, authentication failure or ambiguous process. Do not guess credentials, retry login automatically or disable verification.

## Protect accounts

Keep passwords, private keys, panel logins, sealed files and connection strings out of chat, tool arguments, reports and Git. Use the local interactive password prompt. Linux profile files must never contain a password. Use the desktop keyring with a trusted askpass helper, a key with ssh-agent, or interactive entry in the user's own terminal. Never inspect a secret file to prove a password was saved. Use status flags and the optional single `whoami` check. Control panel credentials are separate from SSH. Saving locally does not change any remote password.

## Connect and verify

Start an SSH tunnel only on explicit request for an authorized profile. Before `Stop`, establish that the user wants to disconnect that managed tunnel. Do not stop a foreign process, change Windows proxy settings, alter server services or create startup tasks as a side effect.

For Linux Codex connectivity, see [Codex CLI](references/linux/setup.md#codex-cli). Check the local proxy protocol, inherited daemon settings and SSH route. Report HTTPS, WebSocket handshake and a requested live model response separately.

For panel controls on Linux see [Linux setup](references/linux/setup.md). On Windows use the following commands for requested checks.

```powershell
& $tool Test -ProfileName $profileName -Sites Google,ChatGPT,GitHub -Rounds 1 | ConvertTo-Json -Depth 5
& $tool Watch -ProfileName $profileName -Count 10
```

Use `-DownloadMB 10` or the panel speed button only for a requested bandwidth test. On Windows, use `Monitor` for the visible panel. For privacy, disclose that exit checks contact ipify, site checks fetch public URLs without account credentials, and a download uses Cloudflare. See [measurement and troubleshooting](references/measure.md) for output fields and recovery.

Report the local port and transport, whether the exit matched, ICMP separately from HTTP, per-site responses and any failed or untested stages. Do not claim a successful login from a public HTTP response or attribute all applications to one proxy. Do not print the actual public IP unless requested.
