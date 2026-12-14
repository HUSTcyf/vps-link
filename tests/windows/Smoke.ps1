#Requires -Version 5.1
# Offline tests. Use a new temporary LOCALAPPDATA and synthetic values only.
$ErrorActionPreference='Stop'
Set-StrictMode -Version 3
$root=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$entry=Join-Path $root 'scripts\windows\vps-link.ps1'
$original=$env:LOCALAPPDATA
$work=Join-Path ([IO.Path]::GetTempPath()) ('vps-link-smoke-'+[guid]::NewGuid().ToString('N'))
$script:checks=0
function Assert-Case([bool]$Ok,[string]$Name) {
    if (!$Ok) { throw "Failed: $Name" }
    ++$script:checks
}
function Assert-Rejection([scriptblock]$Call,[string]$Pattern) {
    $rejected=$false
    try { & $Call | Out-Null } catch { $rejected=$_.Exception.Message -like $Pattern }
    Assert-Case $rejected $Pattern
}
function Read-Host([string]$Prompt,[switch]$AsSecureString) {
    if (!$AsSecureString) { throw 'Expected a hidden input field.' }
    $s=$synthetic
    if ($mismatch -and $Prompt -like 'Repeat*') { $s+='x' }
    ConvertTo-SecureString -String $s -AsPlainText -Force
}
function New-TestKey([string]$Tail) {
    $raw='AAAAC3NzaC1lZDI1NTE5AAAAI'+$Tail*43
    $sha=[Security.Cryptography.SHA256]::Create()
    try {
        $sum=$sha.ComputeHash([Convert]::FromBase64String($raw))
        @{HostPublicKey="ssh-ed25519 $raw"; Fingerprint='SHA256:'+([Convert]::ToBase64String($sum)).TrimEnd('=')}
    } finally { $sha.Dispose() }
}

try {
    $env:LOCALAPPDATA=Join-Path $root 'tests'
    Assert-Rejection { & $entry Status -ProfileName test } 'Profiles must be stored outside*'
    $env:LOCALAPPDATA=$work
    $profileDir=Join-Path $work 'VpsLink\profiles\test'
    $init=@{ProfileName='test'; Server='192.0.2.42'; User='example'}
    $setup=& $entry Init @init
    Assert-Case $setup.Created 'create'
    Assert-Rejection { & $entry Init @init } 'Profile already exists*'
    Assert-Rejection { & $entry Init -ProfileName bad -Server 'invalid name' } 'Invalid profile*'
    Assert-Rejection { & $entry Start -ProfileName test -Server '192.0.2.1' } 'Option*'
    Assert-Rejection { & $entry Init -Server 192.0.2.1 -IdentityFile '\\example.invalid\share\key' } 'Provide a full local*'
    Assert-Rejection { & $entry Init -Server 192.0.2.1 -Mode Http -ClientPath $work } 'Expected a regular*'
    $p1=New-TestKey 'A'
    $p2=New-TestKey 'B'
    $pin=& $entry Trust -ProfileName test @p1
    Assert-Case ($pin.Pinned -and $pin.Fingerprint -ceq $p1.Fingerprint) 'verified pin'
    Assert-Rejection { & $entry Trust -ProfileName test @p2 } 'A different key*'
    Assert-Rejection { & $entry Trust -ProfileName test -HostPublicKey $p1.HostPublicKey -Fingerprint $p2.Fingerprint -ReplacePin } 'Fingerprint mismatch*'
    $mismatch=$false
    $synthetic='演示-'+[guid]::NewGuid().ToString('N')
    $saved=& $entry SetPassword -ProfileName test
    $secret=Join-Path $profileDir 'ssh.dpapi'
    $cipher=[IO.File]::ReadAllText($secret)
    Assert-Case ($saved.SavedLocally -and !$saved.RemoteChanged -and !$cipher.Contains($synthetic)) 'protected local secret'
    $mismatch=$true
    Assert-Rejection { & $entry SetPassword -ProfileName test } 'Empty or mismatched*'
    Assert-Case ([IO.File]::ReadAllText($secret) -ceq $cipher) 'preserve previous password'
    $mismatch=$false
    $synthetic=[guid]::NewGuid().ToString('N')
    $null=& $entry SetPanel -ProfileName test -PanelUser 'separate-panel'
    Assert-Case ([IO.File]::ReadAllText($secret) -ceq $cipher) 'separate panel login'
    $null=& $entry SetPassword -ProfileName test
    Assert-Case ([IO.File]::ReadAllText($secret) -cne $cipher) 'credential update'
    $null=& $entry Init -ProfileName proxy -Mode Http -Server 192.0.2.42 -ClientPath "$env:WINDIR\System32\curl.exe"
    Assert-Rejection { & $entry Stop -ProfileName proxy } 'This action requires*'

    . (Join-Path $root 'scripts\windows\Transport.ps1')
    . (Join-Path $root 'scripts\windows\Measure.ps1')
    $knownHosts=Join-Path $profileDir 'known_hosts'
    Assert-VpsPin
    [IO.File]::WriteAllText($knownHosts,'malformed')
    Assert-Rejection { Assert-VpsPin } 'Invalid local host pin*'
    $cfg=[pscustomobject]@{Mode='Ssh'; ProxyPort=18080; ExpectedExit='192.0.2.42'}
    $ProfileName='test';$Rounds=1;$Sites=@('OpenAI','Google');$DownloadMB=10
    function Get-VpsPing { return 150 }
    function Get-VpsListener { [pscustomobject]@{HasExited=$false; Id=10} }
    function Invoke-VpsProcess($Info,[int]$Seconds) {
        ++$script:count
        $argsText=$Info.Arguments
        if (!$argsText.Contains('socks5h://127.0.0.1:18080')) { throw 'Wrong proxy route' }
        $code=200; $bytes=100
        $response=''
        if ($argsText.Contains('ipify')) { $response=$script:ip }
        if ($argsText.Contains('api.openai')) { $code=401 }
        if ($argsText.Contains('google')) { $code=403 }
        if ($argsText.Contains('cloudflare')) { $bytes=$script:downloadSize }
        return [pscustomobject]@{Code=0;Out=$response+[char]10+"LINK:$code|$script:peer|18080|0.25|2|$bytes"}
    }
    $script:downloadSize=10000000;$script:peer='127.0.0.1';$script:ip=$cfg.ExpectedExit;$script:count=0
    $measured=Test-VpsNetwork
    Assert-Case ($script:count -eq 4 -and $measured.Download.Mbps -eq 40) 'decimal bandwidth'
    Assert-Case ($measured.Sites[0].Result -eq 'AuthRequired' -and $measured.Sites[1].Result -eq 'Refused') 'HTTP classification'
    $script:downloadSize=9000
    Assert-Case ($null -eq (Test-VpsNetwork).Download.Mbps) 'reject incomplete download'
    $script:ip='192.0.2.8';$script:count=0
    Assert-Rejection { Test-VpsNetwork } 'Unexpected exit IP*'
    Assert-Case ($script:count -eq 1) 'stop after wrong exit'
    $script:ip=$cfg.ExpectedExit;$script:peer='192.0.2.10';$script:count=0
    Assert-Rejection { Test-VpsNetwork } 'Proxy exit check failed*'
    Assert-Case ($script:count -eq 1) 'stop after wrong peer'
    "PASS: $script:checks checks"
} finally {
    $env:LOCALAPPDATA=$original
    if ((Test-Path -LiteralPath $work) -and
        (Resolve-Path -LiteralPath $work).Path -eq $work -and
        !((Get-Item -LiteralPath $work).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        foreach ($name in 'test','proxy') {
            $path=Join-Path $work "VpsLink\profiles\$name"
            foreach ($leaf in 'profile.json','panel.dpapi','ssh.dpapi','known_hosts') {
                $f=Join-Path $path $leaf
                if (Test-Path -LiteralPath $f -PathType Leaf) { Remove-Item -LiteralPath $f }
            }
            if (Test-Path -LiteralPath $path) { [IO.Directory]::Delete($path,$false) }
        }
        foreach ($dir in (Join-Path $work 'VpsLink\profiles'),(Join-Path $work 'VpsLink'),$work) {
            if (Test-Path -LiteralPath $dir) { [IO.Directory]::Delete($dir,$false) }
        }
    }
}
