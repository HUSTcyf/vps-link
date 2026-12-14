# Windows VPS 配置

Use 64-bit `powershell.exe`. Set `$tool` to the installed skill's `scripts\windows\vps-link.ps1`. In examples `home` is a local profile name. A profile selects one explicit IPv4 address and one local TCP port. Use another name and free port for a second server. Commands assume the user manages the named server.

## Before connecting

- Check `Get-Command ssh.exe,ssh-keyscan.exe,curl.exe` for SSH mode. Existing proxies need curl.exe and Windows networking cmdlets only. Use the system OpenSSH client when needed.
- Check just the requested port with `Get-NetTCPConnection -LocalPort 11880 -State Listen -ErrorAction SilentlyContinue`. If busy, identify its process locally. Keep an existing connection intact.
- Use a non-root SSH account with TCP forwarding permission where available. An SSH account, a provider control panel account and a provider billing login are separate identities.
- Replace example IPs and paths with values chosen locally. Never import the entire welcome email. Do not put secrets into prompts, command-line parameters or Git.

## SSH setup

1. Create the local profile once. For key authentication add `-IdentityFile "$HOME\.ssh\id_ed25519"` during Init. The key must already be authorized on the server. Use an existing unlocked SSH agent for passphrase-protected keys. The script never copies a private key or edits authorized_keys.

   ```powershell
   & $tool Init -ProfileName home -Server 192.0.2.42 -SshPort 22 -User admin -ProxyPort 11880
   & $tool Fingerprint -ProfileName home
   ```

2. Treat the returned SHA256 fingerprint as an **untrusted candidate**. Obtain the Ed25519 fingerprint independently through a trusted provider console. On a Linux VPS the user can run `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` in that console. Compare it exactly. Stop if mismatched. Never pipe the scanned value into Trust. If keyscan is incompatible, the user may also supply the Ed25519 **public** line from that `.pub` file using `-HostPublicKey` along with the independently verified `-Fingerprint`.

   ```powershell
   $verified = Read-Host 'Verified SHA256 fingerprint from provider console'
   & $tool Trust -ProfileName home -Fingerprint $verified
   ```

   This pins one host key in the profile, separate from the user's normal SSH configuration. After an intentional rebuild use `-ReplacePin` only after the owner approves the new verified fingerprint. A changed key alone is not a reason to replace it. See [StrictHostKeyChecking](https://man.openbsd.org/ssh_config.5#StrictHostKeyChecking).

3. **Password mode only.** Have the user run the following command in a private local PowerShell console. It prompts twice without echoing. Skip for a key profile. Using the command again updates local storage only. If the provider changed a password, update it there first.

   ```powershell
   & $tool SetPassword -ProfileName home
   ```

   The optional `SetPanel` command saves a separate control panel login locally. Only the account name is plain metadata. It does not log in to the website, change a remote password, or pass the panel password to SSH.

   ```powershell
   $panel = Read-Host 'Provider control panel user name'
   & $tool SetPanel -ProfileName home -PanelUser $panel
   ```

4. Test authentication once with `& $tool Check -ProfileName home`. This issues only `whoami`. Stop on failure. A password or keyboard policy error is distinct from a connection timeout. Do not switch to a different credential automatically.

5. When the user requests the connection, run `& $tool Start -ProfileName home`. This is another SSH login, with `-N -D` and a loopback binding. Then run `& $tool Test -ProfileName home`. If the VPS uses outbound NAT, supply the confirmed exit IPv4 with `-ExpectedExit` at Init. Do not silently accept a different exit. Stop only the managed tunnel by its profile with `& $tool Stop -ProfileName home`.

## Existing connections

For a working local HTTP or mixed proxy use `Http`. For SOCKS5 use `Socks`. No SSH credential, host scan or server installation is needed. Confirm the intended client path against the application's installation folder before registering it. An arbitrary listener is not sufficient.

```powershell
$port = 11880  # Set the actual port of the existing client. Do not reuse a port reserved by a managed tunnel.
$socket = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $port -State Listen
Get-Process -Id $socket.OwningProcess | Select-Object Id,ProcessName,Path
$approved = Read-Host 'Enter the verified full path of the existing proxy executable'
& $tool Init -ProfileName current -Mode Http -ClientPath $approved -Server 192.0.2.42 -ProxyPort $port
& $tool Status -ProfileName current
& $tool Test -ProfileName current -Sites Google,ChatGPT | ConvertTo-Json -Depth 5
```

A Windows sing-box installation can keep its existing dual transports, encrypted settings, startup shortcut and system proxy. Register the running mixed listener as `Http`. Do not import DPAPI blobs or assume a particular protocol from the process name. If software updates change the executable path, verify the new file before registering a new profile.

## Local data lifecycle

Passwords are saved with Windows DPAPI for the current account. The encrypted SSH value is passed to an OpenSSH child. A small local helper handles only a password prompt. The panel account is never passed. If an organization blocks compilation or this authentication method, use the key workflow or an existing authorized proxy. Do not weaken machine policy.

Profile metadata and host pins are private. Never print or open credential files as an assistant. To move computers, create a new profile and re-enter passwords locally. To retire a profile, stop the matching managed tunnel first, then have the owner remove only that profile's folder under `%LOCALAPPDATA%\VpsLink\profiles`. Removing the skill directory alone leaves the local profiles and running connections intact.
