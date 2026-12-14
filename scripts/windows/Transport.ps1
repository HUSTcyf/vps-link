function New-VpsProcess([string]$Exe, [string[]]$Arguments) {
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $Exe
    $info.WorkingDirectory = $profileDir
    # Only validated fields and full file paths. No shell, trailing slash or literal quotes.
    $info.Arguments = ($Arguments | ForEach-Object {
        if ($_ -match '["\r\n]|\\$') { throw 'Unsafe argument.' }
        '"' + $_ + '"'
    }) -join ' '
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    foreach ($key in @($info.EnvironmentVariables.Keys)) {
        if ($key -match '(^|_)PROXY$|^SSH_ASKPASS|^VPS_LINK_') { $info.EnvironmentVariables.Remove($key) }
    }
    return $info
}

function Invoke-VpsProcess($Info,[int]$Seconds) {
    $p = [Diagnostics.Process]::Start($Info)
    try {
        $p.StandardInput.Close()
        $stdout = $p.StandardOutput.ReadToEndAsync()
        $stderr = $p.StandardError.ReadToEndAsync()
        if (!$p.WaitForExit(1000*$Seconds)) {
            if (!$p.HasExited) { $p.Kill(); [void]$p.WaitForExit(1500) }
            throw 'The command timed out. No automatic retry.'
        }
        return [pscustomobject]@{ Code=$p.ExitCode; Out=$stdout.Result; Err=$stderr.Result }
    } finally { $p.Dispose() }
}

function Get-HostFingerprint([string]$Key) {
    if ($Key -cnotmatch '^AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43}$') { throw 'Invalid Ed25519 host key.' }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return 'SHA256:'+[Convert]::ToBase64String($sha.ComputeHash([Convert]::FromBase64String($Key))).TrimEnd('=') }
    finally { $sha.Dispose() }
}

function Get-CandidateKey {
    $info = New-VpsProcess (Join-Path $sshDir 'ssh-keyscan.exe') @('-4','-T','6','-t','ed25519','-p',$cfg.SshPort,$cfg.Server)
    $r = Invoke-VpsProcess $info 10
    $keys = @($r.Out -split '\r?\n' | Where-Object { $_ -match '^\S+ ssh-ed25519 \S+\s*$' })
    if ($r.Code -ne 0 -or $keys.Count -ne 1) {
        throw 'No unique Ed25519 key returned. Check the SSH port or supply the host public key from the provider console.'
    }
    return ($keys[0] -split ' ')[2]
}

function Set-VpsTrust {
    if ($Fingerprint -cnotmatch '^SHA256:[a-zA-Z0-9+/]{43}$') { throw 'An independently confirmed SHA256 fingerprint is required.' }
    $candidate = if ($HostPublicKey) {
        if ($HostPublicKey -cnotmatch '^ssh-ed25519 ([a-zA-Z0-9+/]{68})(?: [^\r\n]*)?$') { throw 'Use the Ed25519 public key only.' }
        $Matches[1]
    } else { Get-CandidateKey }
    if ((Get-HostFingerprint $candidate) -cne $Fingerprint) {
        throw 'Fingerprint mismatch. No change and no authentication attempted.'
    }
    $line = "vps-link-pinned ssh-ed25519 $candidate"
    if ((Test-Path -LiteralPath $knownHosts) -and ([IO.File]::ReadAllText($knownHosts).Trim() -cne $line) -and !$ReplacePin) {
        throw 'A different key is already pinned. Verify the change independently before using -ReplacePin.'
    }
    Save-LocalFile $knownHosts ($line + [char]10) -Replace
    [pscustomobject]@{ Profile=$ProfileName; Pinned=$true; Fingerprint=$Fingerprint }
}

function Get-AskPassHelper {
    $cs = Join-Path $PSScriptRoot 'AskPass.cs'
    $hash = (Get-FileHash -LiteralPath $cs -Algorithm SHA256).Hash.Substring(0,16)
    $exe = Join-Path $profileDir "askpass-$hash.exe"
    Assert-PlainPath $exe
    if (!(Test-Path -LiteralPath $exe -PathType Leaf)) {
        $source = [IO.File]::ReadAllText($cs)
        Add-Type -TypeDefinition $source -Language CSharp -OutputType ConsoleApplication -OutputAssembly $exe -ReferencedAssemblies 'System.dll','System.Security.dll'
    }
    return $exe
}

function Assert-VpsPin {
    if (!(Test-Path -LiteralPath $knownHosts -PathType Leaf)) { throw 'Pin the SSH host key first with Trust.' }
    if ([IO.File]::ReadAllText($knownHosts).Trim() -cnotmatch '^vps-link-pinned ssh-ed25519 ([a-zA-Z0-9+/]{68})$') {
        throw 'Invalid local host pin.'
    }
    [void](Get-HostFingerprint $Matches[1])
}

function New-SshInfo([switch]$Tunnel) {
    if ($cfg.Mode -ne 'Ssh') { throw 'SSH is disabled for an existing-proxy profile.' }
    Assert-VpsPin
    # Relative to the per-profile working directory. Ignore global config, agents
    # with unrelated keys, forwarded credentials, jump hosts and connection sharing.
    $argv = @('-4','-T','-F','NUL','-o','HostKeyAlias=vps-link-pinned',
        '-o','HostKeyAlgorithms=ssh-ed25519','-o','StrictHostKeyChecking=yes',
        '-o','UserKnownHostsFile=known_hosts','-o','GlobalKnownHostsFile=none',
        '-o','UpdateHostKeys=no','-o','ForwardAgent=no','-o','ControlMaster=no',
        '-o','KbdInteractiveAuthentication=no','-o','NumberOfPasswordPrompts=1',
        '-o','ConnectTimeout=10','-o','ConnectionAttempts=1','-o','LogLevel=ERROR',
        '-p',$cfg.SshPort,'-l',$cfg.User)
    if ($cfg.IdentityFile) {
        $argv += @('-i',$cfg.IdentityFile,'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','PreferredAuthentications=publickey')
    } else {
        if (!(Test-Path -LiteralPath $passwordFile -PathType Leaf)) { throw 'Use SetPassword in a private local console first.' }
        $argv += @('-o','PubkeyAuthentication=no','-o','PreferredAuthentications=password','-o','PasswordAuthentication=yes')
    }
    if ($Tunnel) {
        $argv += @('-N','-D',"127.0.0.1:$($cfg.ProxyPort)",'-o','ExitOnForwardFailure=yes',
                   '-o','ServerAliveInterval=25','-o','ServerAliveCountMax=3')
    }
    $argv += $cfg.Server
    if (!$Tunnel) { $argv += 'whoami' }
    $info = New-VpsProcess $sshExe $argv
    if (!$cfg.IdentityFile) {
        try { $saved = [IO.File]::ReadAllText($passwordFile) | ConvertFrom-Json }
        catch { throw 'Cannot read the local credential.' }
        if ($saved.User -cne $cfg.User -or $saved.Sealed -notmatch '^[a-f0-9]{64,}$') { throw 'Unexpected credential format or account.' }
        $info.EnvironmentVariables['SSH_ASKPASS'] = Get-AskPassHelper
        $info.EnvironmentVariables['SSH_ASKPASS_REQUIRE'] = 'force'
        $info.EnvironmentVariables['DISPLAY'] = 'local'
        $info.EnvironmentVariables['VPS_LINK_SEALED'] = $saved.Sealed
    }
    return $info
}

function Stop-SshError([string]$Message) {
    if ($Message -match 'host key|identification has changed|fingerprint') { throw 'SSH host key rejected. Do not replace the pin without independent verification.' }
    if ($Message -match 'permission denied|askpass|bad permissions|authentication') { throw 'SSH authentication failed. Verify the local credential or key. No automatic retry.' }
    if ($Message -match 'refused|timed out|unreachable|reset|banner') { throw 'SSH did not complete the connection. Check the direct path and port.' }
    throw 'SSH failed. Check the server and local OpenSSH installation. No automatic retry.'
}

function Get-VpsListener {
    $port = [int]$cfg.ProxyPort
    $rows = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
    if (!$rows.Count) {
        if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $port) {
            throw 'Listener found but the owner cannot be verified.'
        }
        return
    }
    if ($rows.Count -ne 1 -or $rows[0].LocalAddress -ne '127.0.0.1') {
        throw 'Refusing a non-loopback or ambiguous listener.'
    }
    $proc = Get-Process -Id $rows[0].OwningProcess -ErrorAction Stop
    if (!$proc.Path -or $proc.Path -ne $cfg.ClientPath) { throw 'The port belongs to another executable. Nothing changed.' }
    if ($cfg.Mode -eq 'Ssh') {
        if (!(Test-Path -LiteralPath $ownerFile)) { throw 'Unmanaged SSH listener. No action taken.' }
        $owner = [IO.File]::ReadAllText($ownerFile) | ConvertFrom-Json
        if ($proc.Id -ne $owner.ProcessId -or $proc.StartTime.ToUniversalTime().Ticks.ToString() -cne $owner.Ticks) {
            throw 'Listener identity changed. No action taken.'
        }
    }
    return $proc
}

function Test-VpsLogin {
    $r = Invoke-VpsProcess (New-SshInfo) 20
    if ($r.Code -ne 0) { Stop-SshError $r.Err }
    if ($r.Out.Trim() -cne $cfg.User) { throw 'Login responded, but whoami did not exactly match the configured user.' }
    [pscustomobject]@{ Profile=$ProfileName; Authenticated=$true; UserMatched=$true }
}

function Start-VpsTunnel {
    if ($cfg.Mode -ne 'Ssh') { throw 'External proxy clients are read-only.' }
    if (Get-VpsListener) { return Get-VpsStatus }
    $info = New-SshInfo -Tunnel
    $proc = [Diagnostics.Process]::Start($info)
    $ready = $false
    try {
        $proc.StandardInput.Close()
        $deadline = [DateTime]::UtcNow.AddSeconds(20)
        while ([DateTime]::UtcNow -lt $deadline) {
            if ($proc.HasExited) { Stop-SshError $proc.StandardError.ReadToEnd() }
            $listeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
            if (@($listeners | Where-Object Port -eq $cfg.ProxyPort).Count) {
                $owner = Get-NetTCPConnection -State Listen -LocalPort $cfg.ProxyPort -LocalAddress 127.0.0.1 -ErrorAction Stop
                if ($proc.HasExited -or $owner.OwningProcess -ne $proc.Id) { throw 'Local port occupied by another process.' }
                $id = @{ProcessId=$proc.Id; Ticks=$proc.StartTime.ToUniversalTime().Ticks.ToString()}
                Save-LocalFile $ownerFile ($id | ConvertTo-Json -Compress) -Replace
                $result = Get-VpsStatus
                if (!$result.Listening) { throw 'SSH exited before the listener was ready.' }
                $ready = $true
                return $result
            }
            Start-Sleep -Milliseconds 120
        }
        throw 'No local SOCKS listener within 20 seconds.'
    } finally {
        if (!$ready -and !$proc.HasExited) { $proc.Kill(); [void]$proc.WaitForExit(1500) }
        $proc.Dispose()
    }
}

function Stop-VpsTunnel {
    if ($cfg.Mode -ne 'Ssh') { throw 'External proxy clients are read-only.' }
    $proc = Get-VpsListener
    if ($proc) {
        if (!$proc.HasExited) { $proc.Kill() }
        if (!$proc.WaitForExit(4000)) { throw 'The managed SSH process has not exited.' }
        $proc.Dispose()
        if (Test-Path -LiteralPath $ownerFile) { Remove-Item -LiteralPath $ownerFile }
    }
    Get-VpsStatus
}

function Get-VpsStatus {
    $listener = Get-VpsListener
    $win = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
    $http = "127.0.0.1:$($cfg.ProxyPort)"
    $pinned = $false
    if ($cfg.Mode -eq 'Ssh' -and (Test-Path -LiteralPath $knownHosts)) { Assert-VpsPin; $pinned = $true }
    [pscustomobject]@{
        Profile=$ProfileName; Mode=$cfg.Mode; LocalPort=$cfg.ProxyPort; Listening=[bool]$listener
        ProcessId=$(if ($listener) { $listener.Id } else { $null })
        Pinned=$pinned
        PasswordSaved=(Test-Path -LiteralPath $passwordFile)
        PanelSaved=(Test-Path -LiteralPath $panelFile)
        SystemHttpPointsHere=($cfg.Mode -eq 'Http' -and
            $win.PSObject.Properties['ProxyEnable'] -and $win.ProxyEnable -eq 1 -and
            $win.PSObject.Properties['ProxyServer'] -and $win.ProxyServer -eq $http)
    }
}
