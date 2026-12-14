#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('Init','Status','SetPassword','SetPanel','Fingerprint','Trust','Check','Start','Stop','Test','Watch','Monitor')]
    [string]$Action = 'Status',
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$')]
    [string]$ProfileName = 'default',
    [ValidateSet('Ssh','Http','Socks')][string]$Mode = 'Ssh',
    [string]$Server, [string]$ExpectedExit,
    [ValidateRange(1,65535)][int]$SshPort = 22,
    [ValidateRange(1,65535)][int]$ProxyPort = 11880,
    [string]$User = 'root', [string]$IdentityFile, [string]$PanelUser,
    [string]$ClientPath, [string]$Fingerprint, [string]$HostPublicKey, [switch]$ReplacePin,
    [ValidateRange(1,5)][int]$Rounds = 1,
    [ValidateSet('Google','ChatGPT','GitHub','HuggingFace','OpenAI','Gemini','YouTube','DeepSeek')]
    [string[]]$Sites = @('Google','ChatGPT','GitHub','HuggingFace'),
    [ValidateSet(0,1,10,50)][int]$DownloadMB = 0,
    [ValidateRange(1,3600)][int]$Count = 15
)
$ErrorActionPreference='Stop'
Set-StrictMode -Version 3
if ($env:OS -ne 'Windows_NT' -or $PSVersionTable.PSEdition -ne 'Desktop' -or ![Environment]::Is64BitProcess) {
    throw 'Run in 64-bit Windows PowerShell 5.1 (powershell.exe).'
}
if ($ProfileName -match '^(con|prn|aux|nul|com[1-9]|lpt[1-9])$') { throw 'Reserved profile name.' }
. (Join-Path $PSScriptRoot 'Profile.ps1')
. (Join-Path $PSScriptRoot 'Transport.ps1')
. (Join-Path $PSScriptRoot 'Measure.ps1')

$options = @{
    Init=@('Mode','Server','ExpectedExit','SshPort','ProxyPort','User','IdentityFile','ClientPath')
    SetPanel=@('PanelUser')
    Trust=@('Fingerprint','HostPublicKey','ReplacePin')
    Test=@('Sites','Rounds','DownloadMB')
    Watch=@('Count')
}
foreach ($group in $options.Keys) {
    if ($group -eq $Action) { continue }
    foreach ($field in $options[$group]) {
        if ($PSBoundParameters.ContainsKey($field)) { throw "Option -$field is not used by $Action. Check the selected profile." }
    }
}
if ($env:LOCALAPPDATA -notmatch '^[a-zA-Z]:[\\/]') { throw 'A local Windows user data directory is required.' }
$store = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'VpsLink'))
$package = (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) + '\'
if ($store.StartsWith($package,[StringComparison]::OrdinalIgnoreCase)) { throw 'Profiles must be stored outside the skill directory.' }
$profiles = Join-Path $store 'profiles'
$profileDir = Join-Path $profiles $ProfileName
$configPath = Join-Path $profileDir 'profile.json'
$knownHosts = Join-Path $profileDir 'known_hosts'
$passwordFile = Join-Path $profileDir 'ssh.dpapi'
$panelFile = Join-Path $profileDir 'panel.dpapi'
$ownerFile = Join-Path $profileDir 'owner.json'
$sshDir = Join-Path $env:SystemRoot 'System32\OpenSSH'
$sshExe = Join-Path $sshDir 'ssh.exe'
foreach ($path in @($store,$profiles,$profileDir,$configPath,$knownHosts,$passwordFile,$panelFile,$ownerFile)) {
    Assert-PlainPath $path
}
if ($Action -eq 'Init') { New-VpsProfile; return }
$cfg = Read-VpsProfile
if ($Action -in 'Fingerprint','Trust','Check','Start','Stop','SetPassword' -and $cfg.Mode -ne 'Ssh') {
    throw 'This action requires an SSH profile. Existing proxies are read-only.'
}
switch ($Action) {
    'Status'      { Get-VpsStatus }
    'SetPassword' { Save-VpsCredential 'SSH' }
    'SetPanel'    { Save-VpsCredential 'Panel' }
    'Fingerprint' { [pscustomobject]@{ Candidate=(Get-HostFingerprint (Get-CandidateKey)); Trusted=$false } }
    'Trust'       { Set-VpsTrust }
    'Check'       { Test-VpsLogin }
    'Start'       { Start-VpsTunnel }
    'Stop'        { Stop-VpsTunnel }
    'Test'        { Test-VpsNetwork }
    'Watch'       { Watch-VpsNetwork }
    'Monitor'     { . (Join-Path $PSScriptRoot 'Panel.ps1'); Show-VpsMonitor }
}
