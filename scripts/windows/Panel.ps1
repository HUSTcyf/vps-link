# Built-in Windows desktop controls. No listener, installation or browser required.
# Run in the host STA. Network operations are asynchronous to keep the form responsive.
function Show-VpsMonitor {
    Add-Type -AssemblyName System.Windows.Forms,System.Drawing,System.Windows.Forms.DataVisualization
    [Windows.Forms.Application]::EnableVisualStyles()
    $form = [Windows.Forms.Form]::new()
    $form.Text = "VPS Link  ·  $ProfileName"
    $form.StartPosition = 'CenterScreen'
    $form.FormBorderStyle = 'FixedSingle'
    $form.MaximizeBox = $false
    $form.BackColor = [Drawing.Color]::FromArgb(244,247,251)
    $form.ForeColor = [Drawing.Color]::FromArgb(23,42,68)
    $form.Font = [Drawing.Font]::new('Segoe UI',10)
    $form.ClientSize = [Drawing.Size]::new(476,410)
    $form.AutoScaleMode = 'Dpi'
    $form.AutoScaleDimensions = [Drawing.SizeF]::new(96,96)
    $icon = Join-Path $PSScriptRoot 'VpsLink.ico'
    if (Test-Path -LiteralPath $icon) { $form.Icon = [Drawing.Icon]::new($icon) }

    function Add-PanelItem($Kind,$Text,$X,$Y,$W,$H,$Size=10) {
        $control=New-Object "System.Windows.Forms.$Kind"
        $control.Text=$Text
        $control.SetBounds($X,$Y,$W,$H)
        if ($Kind -eq 'Label') { $control.TextAlign='MiddleLeft' }
        if ($Size -ne 10) { $control.Font=[Drawing.Font]::new('Segoe UI',[single]$Size,[Drawing.FontStyle]::Bold) }
        $form.Controls.Add($control)
        return $control
    }

    $null=Add-PanelItem Label "VPS Link   /   $($cfg.Server)" 18 9 347 36 14
    $pin=Add-PanelItem CheckBox '置顶' 389 12 75 28
    $pin.Add_CheckedChanged({ $form.TopMost=$pin.Checked })
    $stateLabel=Add-PanelItem Label '正在检查本地端口…' 20 45 440 25
    $rtt=Add-PanelItem Label '延迟  —' 20 78 216 30 12
    $loss=Add-PanelItem Label '丢包  —' 252 78 212 30 12
    $chart=[Windows.Forms.DataVisualization.Charting.Chart]::new()
    $chart.SetBounds(20,118,436,116)
    $area=$chart.ChartAreas.Add('Latency')
    $area.AxisX.Enabled='False'
    $area.AxisY.Minimum=0
    $area.AxisY.LabelStyle.Format='0 ms'
    $area.AxisY.MajorGrid.LineColor=[Drawing.Color]::AliceBlue
    $line=$chart.Series.Add('ICMP')
    $line.ChartType='Line'; $line.Color=[Drawing.Color]::RoyalBlue; $line.BorderWidth=2
    $line.MarkerStyle='Circle'; $line.MarkerSize=3
    $miss=$chart.Series.Add('No reply')
    $miss.ChartType='Point'; $miss.MarkerStyle='Cross'; $miss.MarkerSize=7; $miss.Color=[Drawing.Color]::Firebrick
    $form.Controls.Add($chart)
    $stats=Add-PanelItem Label '最近 60 个样本   ·   直接 ICMP' 20 236 436 25
    $network=Add-PanelItem Label '本机网卡总速率   ·   等待采样' 20 264 436 26
    $result=Add-PanelItem Label '点击核对出口，通过本地代理检测公网地址。' 20 300 436 36
    $check=Add-PanelItem Button '核对出口' 20 350 200 38
    $speed=Add-PanelItem Button '测速 10 MB' 233 350 223 38
    $entry=Join-Path $PSScriptRoot 'vps-link.ps1'
    $pending=[Collections.Queue]::new()
    $history=[Collections.Queue]::new()
    $ctx=@{Job=$null; Async=$null; Tick=0; Nic=$null; Listener=$null; LastRead=0; Rx=0; Tx=0}
    $watch=[Diagnostics.Stopwatch]::StartNew()

    function Request-PanelTest([int]$Size) {
        if ($ctx.Job) { return }
        $result.Text='正在通过本地代理检测…'
        $check.Enabled=$speed.Enabled=$false
        $ctx.Job=[PowerShell]::Create()
        [void]$ctx.Job.AddCommand($entry).AddParameter('Action','Test').AddParameter('ProfileName',$ProfileName).AddParameter('Sites',[string[]]@()).AddParameter('DownloadMB',$Size)
        $ctx.Async=$ctx.Job.BeginInvoke()
    }
    $check.Add_Click({ Request-PanelTest 0 })
    $speed.Add_Click({ Request-PanelTest 10 })

    function Update-PanelLocal {
        try {
            $proc=Get-VpsListener
            $client=if ($proc) { "$($proc.ProcessName)  ·  PID $($proc.Id)" } else { '未监听' }
            $stateLabel.Text="$(Get-VpsProxy)   ·   $client"
            $ctx.Listener=if ($proc) { $proc.Id } else { $null }
        } catch {
            $ctx.Listener=$null
            $stateLabel.Text='本地端口归属未通过检查'
        }
        if (!$ctx.Listener) { $result.Text='未找到匹配的本地代理。' }
        $check.Enabled=$speed.Enabled=([bool]$ctx.Listener -and !$ctx.Job)
        try {
            $sock=[Net.Sockets.Socket]::new('InterNetwork','Dgram','Udp')
            try {
                # UDP connect only selects the outgoing route. No datagram is sent.
                $sock.Connect([Net.IPAddress]::Parse($cfg.Server),[int]$cfg.SshPort)
                $ip=$sock.LocalEndPoint.Address
            } finally { $sock.Dispose() }
            $ctx.Nic=[Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() |
                Where-Object { $_.GetIPProperties().UnicastAddresses.Address -contains $ip } | Select-Object -First 1
        } catch { $ctx.Nic=$null }
    }

    function Update-PanelSample {
        if ($ctx.Tick % 6 -eq 0) { Update-PanelLocal }
        ++$ctx.Tick
        $ping=[Net.NetworkInformation.Ping]::new()
        $pending.Enqueue(@{Ping=$ping;Task=$ping.SendPingAsync($cfg.Server,2000)})
        while ($pending.Count -and $pending.Peek().Task.IsCompleted) {
            $next=$pending.Dequeue()
            $ms=$null
            try { if ($next.Task.Result.Status -eq 'Success') { $ms=[int]$next.Task.Result.RoundtripTime } }
            catch { $ms=$null }
            finally { $next.Ping.Dispose() }
            $history.Enqueue($ms)
            if ($history.Count -gt 60) { [void]$history.Dequeue() }
        }
        $line.Points.Clear(); $miss.Points.Clear()
        $i=0; $dropped=0; $sum=0
        foreach ($value in $history) {
            ++$i
            if ($null -eq $value) {
                ++$dropped
                [void]$miss.Points.AddXY($i,0)
                $n=$line.Points.AddXY($i,0);$line.Points[$n].IsEmpty=$true
            } else { [void]$line.Points.AddXY($i,[double]$value); $sum+=$value }
        }
        if ($i) {
            $rtt.Text=if ($null -eq $value) { '延迟   超时' } else { "延迟   $value ms" }
            $loss.Text="丢包   $([math]::Round(100*$dropped/$i,1))%"
            $avg=if ($i -gt $dropped) { "$([math]::Round($sum/($i-$dropped))) ms" } else { '—' }
            $stats.Text="ICMP   ·   最近 $i 次   ·   平均 $avg   ·   未回包 $dropped 次"
        }
        try {
            $nicStats=$ctx.Nic.GetIPStatistics()
            $at=$watch.ElapsedMilliseconds
            if ($ctx.LastRead -and $ctx.Nic.Id -eq $ctx.NicId -and $at -gt $ctx.LastRead -and
                $nicStats.BytesReceived -ge $ctx.Rx -and $nicStats.BytesSent -ge $ctx.Tx) {
                $k=0.008/($at-$ctx.LastRead)
                $network.Text='网卡总速率   ·   下载 {0:N2}   ·   上传 {1:N2} Mbps' -f (($nicStats.BytesReceived-$ctx.Rx)*$k),(($nicStats.BytesSent-$ctx.Tx)*$k)
            }
            $ctx.Rx=$nicStats.BytesReceived; $ctx.Tx=$nicStats.BytesSent; $ctx.LastRead=$at; $ctx.NicId=$ctx.Nic.Id
        } catch { $ctx.LastRead=0; $network.Text='网卡总速率   ·   暂不可用' }
        if ($ctx.Job -and $ctx.Async.IsCompleted) {
            try {
                $data=$ctx.Job.EndInvoke($ctx.Async) | Select-Object -Last 1
                if ($ctx.Job.HadErrors -or !$data.ExitMatched) { throw 'Not verified' }
                $result.Text='出口匹配  ·  '+(Get-Date -Format HH:mm:ss)
                if ($data.Download) {
                    if ($data.Download.Mbps) { $result.Text+="  ·  VPS 下载 $($data.Download.Mbps) Mbps" }
                    else { $result.Text+='  ·  下载未完成' }
                }
            } catch { $result.Text='出口未确认或代理已变化，请重新检查。' }
            finally { $ctx.Job.Dispose(); $ctx.Job=$null; Update-PanelLocal }
        }
    }

    $timer=[Windows.Forms.Timer]::new()
    $timer.Interval=1000
    $timer.Add_Tick({ try { Update-PanelSample } catch { $stats.Text='当前采样失败，等待下次刷新。' } })
    try {
        Update-PanelSample
        $timer.Start()
        [void]$form.ShowDialog()
    } finally {
        $timer.Stop(); $timer.Dispose()
        if ($ctx.Job) { $ctx.Job.Stop(); $ctx.Job.Dispose() }
        foreach ($p in $pending) { $p.Ping.Dispose() }
        $form.Dispose()
    }
}
