# Windows PowerShell 5.1. Loaded from vps-link.ps1, never from a profile.
function Assert-PlainPath([string]$Path) {
    if ((Test-Path -LiteralPath $Path) -and
        ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Refusing a symbolic link or junction in the local profile.'
    }
}

function Save-LocalFile([string]$Path, [string]$Text, [switch]$Replace) {
    Assert-PlainPath $Path
    $temp = Join-Path $profileDir ([IO.Path]::GetRandomFileName())
    try {
        $file = [IO.File]::Open($temp, 'CreateNew', 'Write', 'None')
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($Text)
            $file.Write($bytes,0,$bytes.Length)
        } finally { $file.Dispose() }
        if ($Replace -and [IO.File]::Exists($Path)) {
            [IO.File]::Replace($temp,$Path,[NullString]::Value)
        } else {
            [IO.File]::Move($temp,$Path)
        }
    } finally {
        if ([IO.File]::Exists($temp)) { Remove-Item -LiteralPath $temp }
    }
}

function Test-Address([string]$Address) {
    $ip = $null
    return ([Net.IPAddress]::TryParse($Address,[ref]$ip) -and
            $ip.AddressFamily -eq [Net.Sockets.AddressFamily]::InterNetwork -and
            $ip.ToString() -ceq $Address -and $ip.GetAddressBytes()[0] -ge 1 -and
            $ip.GetAddressBytes()[0] -lt 224)
}

function Get-LocalVpsFile([string]$Path, [switch]$Executable) {
    # Validate syntax before asking any provider to resolve the path.
    if ($Path -notmatch '^[a-zA-Z]:[\\/][^:"\r\n%]+$') {
        throw 'Provide a full local file path. Network and provider paths are not accepted.'
    }
    $drive = [IO.DriveInfo]::new($Path.Substring(0,1))
    if ($drive.DriveType -notin 'Fixed','Removable') { throw 'The file must be stored on a local drive.' }
    $full = [IO.Path]::GetFullPath($Path)
    $check = $drive.RootDirectory.FullName
    foreach ($part in $full.Substring(3).Split('\')) {
        $check = Join-Path $check $part
        Assert-PlainPath $check
    }
    if (!(Test-Path -LiteralPath $full -PathType Leaf) -or
        ($Executable -and [IO.Path]::GetExtension($full) -ne '.exe')) {
        throw 'Expected a regular local key file or an .exe client file.'
    }
    return $full
}

function Assert-VpsProfile($Config) {
    if ($Config.Version -ne 1 -or $Config.Mode -notin 'Ssh','Http','Socks' -or
        !(Test-Address $Config.Server) -or !(Test-Address $Config.ExpectedExit) -or
        $Config.ProxyPort -notmatch '^[0-9]{1,5}$' -or [int]$Config.ProxyPort -lt 1 -or [int]$Config.ProxyPort -gt 65535 -or
        $Config.SshPort -notmatch '^[0-9]{1,5}$' -or [int]$Config.SshPort -lt 1 -or [int]$Config.SshPort -gt 65535 -or
        $Config.User -cnotmatch '^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,63}$') {
        throw 'Invalid profile fields. Check the IPv4 addresses, user name and ports.'
    }
    if ($Config.Mode -eq 'Ssh') {
        if ($Config.ClientPath -ne $sshExe) { throw 'Unexpected SSH client.' }
        if ($Config.IdentityFile) { [void](Get-LocalVpsFile $Config.IdentityFile) }
    } else { [void](Get-LocalVpsFile $Config.ClientPath -Executable) }
}

function New-VpsProfile {
    if (Test-Path -LiteralPath $profileDir) {
        throw 'Profile already exists or contains old state. Choose a different name.'
    }
    if (!$Server) { throw 'Use -Server with the IPv4 address of your own VPS.' }
    $client = $sshExe
    $identity = ''
    if ($Mode -eq 'Ssh') {
        if ($ClientPath) { throw '-ClientPath is for an existing proxy.' }
        if ($IdentityFile) { $identity = Get-LocalVpsFile $IdentityFile }
    } else {
        if ($IdentityFile) { throw 'An existing proxy needs no SSH key.' }
        if (!$ClientPath) { throw 'Use -ClientPath to identify the expected proxy owner.' }
        $client = Get-LocalVpsFile $ClientPath -Executable
    }
    $cfg = [pscustomobject]@{
        Version=1; Mode=$Mode; Server=$Server; SshPort=$SshPort; User=$User
        ProxyPort=$ProxyPort; ExpectedExit=$(if ($ExpectedExit) { $ExpectedExit } else { $Server })
        IdentityFile=$identity; ClientPath=$client
    }
    Assert-VpsProfile $cfg
    [void][IO.Directory]::CreateDirectory($profiles)
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true,$false)
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sid,'FullControl',
        'ContainerInherit,ObjectInherit','None','Allow'))
    [void][IO.Directory]::CreateDirectory($profileDir,$acl)
    Save-LocalFile $configPath ($cfg | ConvertTo-Json -Compress)
    [pscustomobject]@{ Profile=$ProfileName; Mode=$Mode; Created=$true; Port=$ProxyPort }
}

function Read-VpsProfile {
    if (!(Test-Path -LiteralPath $configPath -PathType Leaf)) { throw 'No such profile. Run Init first.' }
    try { $cfg = [IO.File]::ReadAllText($configPath) | ConvertFrom-Json }
    catch { throw 'Unreadable profile. No data printed.' }
    Assert-VpsProfile $cfg
    return $cfg
}

function Test-SameSecret([securestring]$First,[securestring]$Second) {
    if (!$First -or !$Second -or !$First.Length -or $First.Length -ne $Second.Length) { return $false }
    $m = [Runtime.InteropServices.Marshal]
    $a = $b = [IntPtr]::Zero
    try {
        $a = $m::SecureStringToBSTR($First)
        $b = $m::SecureStringToBSTR($Second)
        $diff = 0
        for ($i=0; $i -lt 2*$First.Length; $i+=2) {
            $diff = $diff -bor ($m::ReadInt16($a,$i) -bxor $m::ReadInt16($b,$i))
        }
        return $diff -eq 0
    } finally {
        if ($a -ne [IntPtr]::Zero) { $m::ZeroFreeBSTR($a) }
        if ($b -ne [IntPtr]::Zero) { $m::ZeroFreeBSTR($b) }
    }
}

function Save-VpsCredential([string]$Kind) {
    $panel = $Kind -eq 'Panel'
    if ($panel -and !$PanelUser) { throw 'Provide the control panel account with -PanelUser.' }
    if (!$panel -and ($cfg.Mode -ne 'Ssh' -or $cfg.IdentityFile)) {
        throw 'This profile does not use an SSH password.'
    }
    $name = if ($panel) { $PanelUser } else { $cfg.User }
    $path = if ($panel) { $panelFile } else { $passwordFile }
    $first = $again = $roundtrip = $null
    try {
        $first = Read-Host -Prompt "$Kind password (local save only)" -AsSecureString
        $again = Read-Host -Prompt 'Repeat password' -AsSecureString
        if (!(Test-SameSecret $first $again)) { throw 'Empty or mismatched passwords. Nothing saved.' }
        $cipher = ConvertFrom-SecureString -SecureString $first
        $roundtrip = ConvertTo-SecureString -String $cipher
        if (!(Test-SameSecret $first $roundtrip)) { throw 'Local DPAPI round trip failed.' }
        $data = @{User=$name; Sealed=$cipher} | ConvertTo-Json -Compress
        Save-LocalFile $path $data -Replace
        [pscustomobject]@{Profile=$ProfileName; Account=$Kind; SavedLocally=$true; RemoteChanged=$false}
    } finally {
        foreach ($item in @($first,$again,$roundtrip)) { if ($item) { $item.Dispose() } }
    }
}
