param(
    [switch]$Test
)

$ErrorActionPreference = "SilentlyContinue"

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Net.Http
Add-Type -AssemblyName System.Web.Extensions

[System.Windows.Forms.Application]::EnableVisualStyles()

$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppName = "BarkLeadSiren"
$RegRunPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$MutexName = "Local\BarkLeadSirenTeamMutex"

# Prevent duplicate background instances (skip check in -Test mode)
$script:AppMutex = $null
if (-not $Test) {
    $createdNew = $false
    $script:AppMutex = New-Object System.Threading.Mutex($true, $MutexName, [ref]$createdNew)
    if (-not $createdNew) {
        if ($script:AppMutex) { $script:AppMutex.Dispose() }
        exit 0
    }
}

# Load configuration
$Config = @{
    ntfy_topic        = "bark-leads-siren-9d4e2a7f1c8b3065"
    sheet_url         = ""
    max_siren_seconds = 25
    auto_startup      = $true
}

$ConfigPath = Join-Path $AppDir "siren_config.json"
if (Test-Path $ConfigPath) {
    try {
        $rawCfg = Get-Content -Path $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($rawCfg.ntfy_topic) { $Config.ntfy_topic = [string]$rawCfg.ntfy_topic }
        if ($null -ne $rawCfg.sheet_url) { $Config.sheet_url = [string]$rawCfg.sheet_url }
        if ($rawCfg.max_siren_seconds) { $Config.max_siren_seconds = [Math]::Max(5, [int]$rawCfg.max_siren_seconds) }
        if ($null -ne $rawCfg.auto_startup) { $Config.auto_startup = [bool]$rawCfg.auto_startup }
    } catch {}
}

$WavPath = Join-Path $AppDir "siren.wav"
$VbsPath = Join-Path $AppDir "Start_Bark_Siren.vbs"

function Get-StartupCommand {
    if (Test-Path $VbsPath) {
        return "wscript.exe `"$VbsPath`""
    }
    $psScript = Join-Path $AppDir "BarkLeadSiren.ps1"
    return "powershell.exe -NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$psScript`""
}

function Test-StartupEnabled {
    try {
        $item = Get-ItemProperty -Path $RegRunPath -Name $AppName -ErrorAction Stop
        return ($null -ne $item.$AppName)
    } catch {
        return $false
    }
}

function Set-StartupEnabled([bool]$Enabled) {
    try {
        if ($Enabled) {
            if (-not (Test-Path $RegRunPath)) {
                New-Item -Path $RegRunPath -Force | Out-Null
            }
            Set-ItemProperty -Path $RegRunPath -Name $AppName -Value (Get-StartupCommand) -Force
        } else {
            Remove-ItemProperty -Path $RegRunPath -Name $AppName -ErrorAction SilentlyContinue
        }
    } catch {}
}

function New-SirenTrayIcon([bool]$Muted) {
    $bmp = New-Object System.Drawing.Bitmap(32, 32)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $bgColor = if ($Muted) { [System.Drawing.Color]::FromArgb(115, 115, 125) } else { [System.Drawing.Color]::FromArgb(220, 38, 38) }
    $bgBrush = New-Object System.Drawing.SolidBrush($bgColor)
    $whiteBrush = [System.Drawing.Brushes]::White
    $whitePen = New-Object System.Drawing.Pen([System.Drawing.Color]::White, 2)

    $g.FillEllipse($bgBrush, 2, 2, 28, 28)
    $g.DrawEllipse($whitePen, 2, 2, 28, 28)
    $g.FillPie($whiteBrush, 9, 8, 14, 14, 180, 180)
    $g.FillRectangle($whiteBrush, 8, 15, 16, 7)
    $g.FillRectangle($whiteBrush, 6, 22, 20, 3)

    if ($Muted) {
        $slashPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(248, 113, 113), 3)
        $g.DrawLine($slashPen, 6, 6, 26, 26)
        $slashPen.Dispose()
    }

    $hIcon = $bmp.GetHicon()
    $icon = [System.Drawing.Icon]::FromHandle($hIcon)
    $bgBrush.Dispose()
    $whitePen.Dispose()
    $g.Dispose()
    $bmp.Dispose()
    return $icon
}

$script:Muted = $false
$script:SoundPlayer = $null
if (Test-Path $WavPath) {
    $script:SoundPlayer = New-Object System.Media.SoundPlayer($WavPath)
}

$script:StopTimer = New-Object System.Windows.Forms.Timer
$script:StopTimer.Interval = $Config.max_siren_seconds * 1000
$script:StopTimer.Add_Tick({
    Stop-SirenAudio
})

function Start-SirenAudio {
    if ($script:Muted) { return }
    Stop-SirenAudio
    if ($null -ne $script:SoundPlayer) {
        try {
            $script:SoundPlayer.Load()
            $script:SoundPlayer.PlayLooping()
            $script:StopTimer.Start()
            return
        } catch {}
    }
    [System.Media.SystemSounds]::Exclamation.Play()
}

function Stop-SirenAudio {
    $script:StopTimer.Stop()
    if ($null -ne $script:SoundPlayer) {
        try { $script:SoundPlayer.Stop() } catch {}
    }
}

$script:ActivePopup = $null

function Show-LeadPopup([string]$Title, [string]$Message) {
    Start-SirenAudio

    if ($null -ne $script:ActivePopup -and -not $script:ActivePopup.IsDisposed) {
        try { $script:ActivePopup.Close(); $script:ActivePopup.Dispose() } catch {}
    }

    $form = New-Object System.Windows.Forms.Form
    $form.Text = "NEW BARK LEAD"
    $form.TopMost = $true
    $form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
    $form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.BackColor = [System.Drawing.Color]::FromArgb(24, 24, 27)
    $form.Size = New-Object System.Drawing.Size(460, 250)

    $workArea = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $form.Location = New-Object System.Drawing.Point(
        [Math]::Max(20, $workArea.Right - $form.Width - 24),
        [Math]::Max(20, $workArea.Bottom - $form.Height - 24)
    )

    $banner = New-Object System.Windows.Forms.Panel
    $banner.Dock = [System.Windows.Forms.DockStyle]::Top
    $banner.Height = 46
    $banner.BackColor = [System.Drawing.Color]::FromArgb(220, 38, 38)

    $titleLbl = New-Object System.Windows.Forms.Label
    $titleLbl.Text = $Title
    $titleLbl.ForeColor = [System.Drawing.Color]::White
    $titleLbl.Font = New-Object System.Drawing.Font("Segoe UI", 12, [System.Drawing.FontStyle]::Bold)
    $titleLbl.Dock = [System.Windows.Forms.DockStyle]::Fill
    $titleLbl.TextAlign = [System.Drawing.ContentAlignment]::MiddleLeft
    $titleLbl.Padding = New-Object System.Windows.Forms.Padding(14, 0, 10, 0)
    $banner.Controls.Add($titleLbl)

    $timeLbl = New-Object System.Windows.Forms.Label
    $timeLbl.Text = "Received at " + (Get-Date -Format "hh:mm:ss tt")
    $timeLbl.ForeColor = [System.Drawing.Color]::FromArgb(161, 161, 170)
    $timeLbl.Font = New-Object System.Drawing.Font("Segoe UI", 9)
    $timeLbl.Location = New-Object System.Drawing.Point(16, 58)
    $timeLbl.AutoSize = $true

    $msgLbl = New-Object System.Windows.Forms.Label
    $msgLbl.Text = $Message
    $msgLbl.ForeColor = [System.Drawing.Color]::FromArgb(244, 244, 245)
    $msgLbl.Font = New-Object System.Drawing.Font("Segoe UI", 11, [System.Drawing.FontStyle]::Bold)
    $msgLbl.Location = New-Object System.Drawing.Point(16, 84)
    $msgLbl.Size = New-Object System.Drawing.Size(416, 72)

    $stopBtn = New-Object System.Windows.Forms.Button
    $stopBtn.Text = "STOP SIREN"
    $stopBtn.BackColor = [System.Drawing.Color]::FromArgb(239, 68, 68)
    $stopBtn.ForeColor = [System.Drawing.Color]::White
    $stopBtn.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $stopBtn.FlatAppearance.BorderSize = 0
    $stopBtn.Font = New-Object System.Drawing.Font("Segoe UI", 10, [System.Drawing.FontStyle]::Bold)
    $stopBtn.Location = New-Object System.Drawing.Point(16, 164)
    $stopBtn.Size = New-Object System.Drawing.Size(140, 38)
    $stopBtn.Add_Click({
        Stop-SirenAudio
        $form.Close()
        if ($Test) { [System.Windows.Forms.Application]::ExitThread() }
    })

    $form.Controls.Add($banner)
    $form.Controls.Add($timeLbl)
    $form.Controls.Add($msgLbl)
    $form.Controls.Add($stopBtn)

    if (-not [string]::IsNullOrWhiteSpace($Config.sheet_url)) {
        $sheetBtn = New-Object System.Windows.Forms.Button
        $sheetBtn.Text = "Open Google Sheet"
        $sheetBtn.BackColor = [System.Drawing.Color]::FromArgb(37, 99, 235)
        $sheetBtn.ForeColor = [System.Drawing.Color]::White
        $sheetBtn.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
        $sheetBtn.FlatAppearance.BorderSize = 0
        $sheetBtn.Font = New-Object System.Drawing.Font("Segoe UI", 10, [System.Drawing.FontStyle]::Bold)
        $sheetBtn.Location = New-Object System.Drawing.Point(272, 164)
        $sheetBtn.Size = New-Object System.Drawing.Size(160, 38)
        $sheetBtn.Add_Click({
            Stop-SirenAudio
            Start-Process $Config.sheet_url
            $form.Close()
            if ($Test) { [System.Windows.Forms.Application]::ExitThread() }
        })
        $form.Controls.Add($sheetBtn)
    }

    $form.Add_FormClosing({
        Stop-SirenAudio
        if ($Test) { [System.Windows.Forms.Application]::ExitThread() }
    })

    $script:ActivePopup = $form
    $form.Show()
    $form.Activate()
}

# Shared queue for background SSE stream -> UI thread
$AlertQueue = New-Object "System.Collections.Concurrent.ConcurrentQueue[psobject]"
$SyncState = [hashtable]::Synchronized(@{ Stop = $false })

$WorkerRunspace = $null
$WorkerPS = $null
$WorkerHandle = $null

function Start-NtfyWorker {
    $WorkerRunspace = [runspacefactory]::CreateRunspace()
    $WorkerRunspace.Open()
    $WorkerPS = [powershell]::Create()
    $WorkerPS.Runspace = $WorkerRunspace

    [void]$WorkerPS.AddScript({
        param($Topic, $AlertQueue, $SyncState)

        Add-Type -AssemblyName System.Net.Http
        Add-Type -AssemblyName System.Web.Extensions
        [System.Net.ServicePointManager]::SecurityProtocol = [System.Net.SecurityProtocolType]::Tls12

        $startupEpoch = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        $seenIds = New-Object "System.Collections.Generic.HashSet[string]"
        $lastSeenId = ""
        $backoffSec = 3
        $serializer = New-Object System.Web.Script.Serialization.JavaScriptSerializer

        while (-not $SyncState.Stop) {
            $client = $null
            $stream = $null
            $reader = $null
            try {
                $url = "https://ntfy.sh/$Topic/sse"
                if ($lastSeenId) {
                    $url += "?since=$lastSeenId"
                }

                $client = New-Object System.Net.Http.HttpClient
                $client.Timeout = [System.Threading.Timeout]::InfiniteTimeSpan
                [void]$client.DefaultRequestHeaders.TryAddWithoutValidation("User-Agent", "BarkLeadSiren/1.0")

                $stream = $client.GetStreamAsync($url).GetAwaiter().GetResult()
                $reader = New-Object System.IO.StreamReader($stream)
                $backoffSec = 3

                while (-not $SyncState.Stop) {
                    $line = $reader.ReadLine()
                    if ($null -eq $line) { break }
                    $trimmed = $line.Trim()
                    if (-not $trimmed.StartsWith("data:")) { continue }
                    $jsonText = $trimmed.Substring(5).Trim()
                    if ([string]::IsNullOrWhiteSpace($jsonText)) { continue }

                    try {
                        $evt = $serializer.DeserializeObject($jsonText)
                    } catch {
                        continue
                    }

                    if ($null -eq $evt -or $evt["event"] -ne "message") { continue }

                    $msgId = [string]$evt["id"]
                    $msgTime = 0
                    if ($evt.ContainsKey("time")) {
                        $msgTime = [int64]$evt["time"]
                    }

                    if (-not [string]::IsNullOrEmpty($msgId)) {
                        if ($seenIds.Contains($msgId)) { continue }
                        [void]$seenIds.Add($msgId)
                        if ($seenIds.Count -gt 300) { $seenIds.Clear() }
                        $lastSeenId = $msgId
                    }

                    if ($msgTime -gt 0 -and $msgTime -lt ($startupEpoch - 5)) {
                        continue
                    }

                    $title = if ($evt.ContainsKey("title") -and $evt["title"]) { [string]$evt["title"] } else { "NEW BARK LEAD!" }
                    $message = if ($evt.ContainsKey("message") -and $evt["message"]) { [string]$evt["message"] } else { "A new lead has been added to Google Sheets." }

                    $AlertQueue.Enqueue([pscustomobject]@{
                        Title   = $title
                        Message = $message
                    })
                }
            } catch {
            } finally {
                if ($reader) { try { $reader.Dispose() } catch {} }
                if ($stream) { try { $stream.Dispose() } catch {} }
                if ($client) { try { $client.Dispose() } catch {} }
            }

            if (-not $SyncState.Stop) {
                Start-Sleep -Seconds $backoffSec
                $backoffSec = [Math]::Min(30, $backoffSec * 2)
            }
        }
    }).AddArgument($Config.ntfy_topic).AddArgument($AlertQueue).AddArgument($SyncState)

    $script:WorkerRunspace = $WorkerRunspace
    $script:WorkerPS = $WorkerPS
    $script:WorkerHandle = $WorkerPS.BeginInvoke()
}

# Setup System Tray Icon (when not running quick -Test)
$TrayIcon = $null
if (-not $Test) {
    if ($Config.auto_startup -and -not (Test-StartupEnabled)) {
        Set-StartupEnabled $true
    }

    $TrayIcon = New-Object System.Windows.Forms.NotifyIcon
    $TrayIcon.Icon = New-SirenTrayIcon $false
    $TrayIcon.Text = "Bark Lead Siren (Armed)"
    $TrayIcon.Visible = $true

    $Menu = New-Object System.Windows.Forms.ContextMenuStrip

    $TestItem = New-Object System.Windows.Forms.ToolStripMenuItem("Test Siren")
    $TestItem.Add_Click({
        $AlertQueue.Enqueue([pscustomobject]@{
            Title   = "TEST SIREN"
            Message = "Siren test triggered from system tray."
        })
    })

    $MuteItem = New-Object System.Windows.Forms.ToolStripMenuItem("Mute Siren")
    $MuteItem.CheckOnClick = $true
    $MuteItem.Add_Click({
        $script:Muted = $MuteItem.Checked
        if ($script:Muted) { Stop-SirenAudio }
        $TrayIcon.Icon = New-SirenTrayIcon $script:Muted
        $TrayIcon.Text = if ($script:Muted) { "Bark Lead Siren (Muted)" } else { "Bark Lead Siren (Armed)" }
    })

    $StartupItem = New-Object System.Windows.Forms.ToolStripMenuItem("Start with Windows")
    $StartupItem.CheckOnClick = $true
    $StartupItem.Checked = Test-StartupEnabled
    $StartupItem.Add_Click({
        Set-StartupEnabled $StartupItem.Checked
    })

    $QuitItem = New-Object System.Windows.Forms.ToolStripMenuItem("Quit")
    $QuitItem.Add_Click({
        $SyncState.Stop = $true
        Stop-SirenAudio
        $TrayIcon.Visible = $false
        $TrayIcon.Dispose()
        [System.Windows.Forms.Application]::ExitThread()
    })

    [void]$Menu.Items.Add($TestItem)
    [void]$Menu.Items.Add($MuteItem)
    [void]$Menu.Items.Add($StartupItem)

    if (-not [string]::IsNullOrWhiteSpace($Config.sheet_url)) {
        $SheetItem = New-Object System.Windows.Forms.ToolStripMenuItem("Open Google Sheet")
        $SheetItem.Add_Click({ Start-Process $Config.sheet_url })
        [void]$Menu.Items.Add($SheetItem)
    }

    [void]$Menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
    [void]$Menu.Items.Add($QuitItem)

    $TrayIcon.ContextMenuStrip = $Menu
    Start-NtfyWorker
} else {
    $AlertQueue.Enqueue([pscustomobject]@{
        Title   = "TEST SIREN"
        Message = "Sample Lead: Acme Plumbing Ltd - London (Web Design)"
    })
}

$PollTimer = New-Object System.Windows.Forms.Timer
$PollTimer.Interval = 200
$PollTimer.Add_Tick({
    $item = $null
    while ($AlertQueue.TryDequeue([ref]$item)) {
        Show-LeadPopup $item.Title $item.Message
    }
})
$PollTimer.Start()

try {
    [System.Windows.Forms.Application]::Run()
} finally {
    $SyncState.Stop = $true
    $PollTimer.Stop()
    Stop-SirenAudio
    if ($TrayIcon) {
        $TrayIcon.Visible = $false
        $TrayIcon.Dispose()
    }
    if ($script:WorkerPS) { try { $script:WorkerPS.Stop(); $script:WorkerPS.Dispose() } catch {} }
    if ($script:WorkerRunspace) { try { $script:WorkerRunspace.Close(); $script:WorkerRunspace.Dispose() } catch {} }
    if ($script:AppMutex) { try { $script:AppMutex.ReleaseMutex(); $script:AppMutex.Dispose() } catch {} }
}
