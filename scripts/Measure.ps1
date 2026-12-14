function Get-VpsPing {
    $p = [System.Net.NetworkInformation.Ping]::new()
    try {
        $reply = $p.Send($cfg.Server,2000)
        if ($reply.Status -eq 'Success') { return [int]$reply.RoundtripTime }
    } catch { return $null }
    finally { $p.Dispose() }
}

function Get-VpsProxy {
    $scheme = if ($cfg.Mode -eq 'Http') { 'http' } else { 'socks5h' }
    return "${scheme}://127.0.0.1:$($cfg.ProxyPort)"
}

function Invoke-VpsWeb([string]$Url,[string]$Proxy,[switch]$ExitCheck,[switch]$Download) {
    $seconds = if ($Download) { 40 } else { 12 }
    $argv = @('-q','--silent','--show-error','--proto','=https','--proxy',$Proxy,
              '--noproxy','localhost.invalid','--connect-timeout','6','--max-time',$seconds)
    if ($ExitCheck) { $argv += @('--max-filesize','256') }
    else { $argv += @('--output','NUL') }
    $argv += @('--write-out','\nLINK:%{http_code}|%{remote_ip}|%{remote_port}|%{time_starttransfer}|%{time_total}|%{size_download}',$Url)
    $tool = Join-Path $env:SystemRoot 'System32\curl.exe'
    $result = Invoke-VpsProcess (New-VpsProcess $tool $argv) ($seconds+4)
    $m = [regex]::Match($result.Out,'(?s)^(.*)\r?\nLINK:(\d{3})\|([^|]*)\|(-?\d+)\|([.\d]+)\|([.\d]+)\|([0-9]+)\s*$')
    if (!$m.Success) { throw 'Missing transfer metrics from Windows curl.' }
    $g = $m.Groups
    $proxyOk = ($g[3].Value -eq '127.0.0.1' -and [int]$g[4].Value -eq $cfg.ProxyPort)
    $ok = ($result.Code -eq 0 -and $proxyOk)
    if ($ExitCheck) {
        if (!$ok -or $g[2].Value -ne '200') { throw 'Proxy exit check failed. No other web requests made.' }
        if ($g[1].Value.Trim() -cne $cfg.ExpectedExit) { throw 'Unexpected exit IP. No other web requests made.' }
        return
    }
    $culture = [Globalization.CultureInfo]::InvariantCulture
    $total = [double]::Parse($g[6].Value,$culture)
    $size = [long]$g[7].Value
    $full = $ok -and $g[2].Value -eq '200' -and $Download -and $size -eq $DownloadMB*1000000 -and $total -gt 0
    [pscustomobject]@{
        CurlExit=$result.Code; LocalPeerMatched=$proxyOk; HttpStatus=[int]$g[2].Value
        FirstByteMs=[math]::Round([double]::Parse($g[5].Value,$culture)*1000)
        TotalMs=[math]::Round($total*1000); Bytes=$size
        Mbps=$(if ($full) { [math]::Round($size*8/1000000/$total,2) } else { $null })
    }
}

function Test-VpsNetwork {
    $targets = [ordered]@{
        Google='https://www.google.com/'; ChatGPT='https://chatgpt.com/'
        GitHub='https://github.com/'; HuggingFace='https://huggingface.co/'
        OpenAI='https://api.openai.com/v1/models'; Gemini='https://gemini.google.com/app'
        YouTube='https://www.youtube.com/'; DeepSeek='https://chat.deepseek.com/'
    }
    $listener = Get-VpsListener
    if (!$listener) { throw 'No local proxy listener. No fallback to a direct connection.' }
    $proxy = Get-VpsProxy
    $icmp = Get-VpsPing
    Invoke-VpsWeb 'https://api.ipify.org/' $proxy -ExitCheck
    $rows = foreach ($i in 1..$Rounds) {
        foreach ($site in @($Sites | Select-Object -Unique)) {
            if ($listener.HasExited) { throw 'Proxy stopped during measurement.' }
            $m = Invoke-VpsWeb $targets[$site] $proxy
            $status = if ($m.CurlExit -or !$m.LocalPeerMatched) { 'TransportError' }
                elseif ($m.HttpStatus -ge 200 -and $m.HttpStatus -lt 300) { 'HTTP2xx' }
                elseif ($m.HttpStatus -eq 401) { 'AuthRequired' }
                elseif ($m.HttpStatus -in 403,429) { 'Refused' }
                elseif ($m.HttpStatus -ge 300 -and $m.HttpStatus -lt 400) { 'Redirect' }
                else { 'HTTPError' }
            [pscustomobject]@{Round=$i; Site=$site; Result=$status; Http=$m.HttpStatus; Curl=$m.CurlExit
                FirstByteMs=$m.FirstByteMs; TotalMs=$m.TotalMs; Bytes=$m.Bytes}
        }
    }
    $speed = $null
    if ($DownloadMB) {
        $url = 'https://speed.cloudflare.com/__down?bytes='+($DownloadMB*1000000)+'&r='+[guid]::NewGuid().ToString('N')
        if ($listener.HasExited) { throw 'Proxy stopped before the download.' }
        $speed = Invoke-VpsWeb $url $proxy -Download
    }
    if ($listener.HasExited -or (Get-VpsListener).Id -ne $listener.Id) { throw 'Proxy changed. Discard the measurements.' }
    [pscustomobject]@{Profile=$ProfileName; LocalProxy=$proxy; ExitMatched=$true; IcmpMs=$icmp
        Sites=@($rows); Download=$speed; TimestampUtc=[DateTime]::UtcNow.ToString('o')}
}

function Watch-VpsNetwork {
    $sent = 0; $lost = 0
    for ($i=0; $i -lt $Count; $i++) {
        $t = [Diagnostics.Stopwatch]::StartNew()
        $listener = Get-VpsListener
        $rtt = Get-VpsPing
        ++$sent
        if ($null -eq $rtt) { ++$lost }
        [pscustomobject]@{Time=(Get-Date -Format HH:mm:ss); Port=$cfg.ProxyPort; Listening=[bool]$listener
            IcmpMs=$rtt; NoReply=$lost; Samples=$sent; LossPct=[math]::Round(100.0*$lost/$sent,1)}
        if ($i+1 -lt $Count -and $t.ElapsedMilliseconds -lt 1000) { Start-Sleep -Milliseconds (1000-$t.ElapsedMilliseconds) }
    }
}
