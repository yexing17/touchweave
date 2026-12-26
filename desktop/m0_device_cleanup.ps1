#requires -Version 5.1
<#
.SYNOPSIS
  Remove only resources created by this M0.1 device-page run: the loopback page
  server process and its matching adb reverse tunnel. Never stops ADB, other
  forward tunnels, browsers, Mask or other TouchWeave processes.
#>
param(
  [Parameter(Mandatory = $true)][string]$OutDir,
  [string]$SessionFile
)
$ErrorActionPreference = 'Stop'
$OutDir = (Resolve-Path -LiteralPath $OutDir).Path
if (-not $SessionFile) { $SessionFile = Join-Path $OutDir 'session.json' }
$session = Get-Content -LiteralPath $SessionFile -Raw -Encoding UTF8 | ConvertFrom-Json
$adb = [string]$session.adb
$port = [int]$session.server_port
$serverPid = [int]$session.server_pid
$serverScript = [string]$session.server_script
$outName = Split-Path -Parent $OutDir
$report = [ordered]@{
  schema = 'touchweave.m0-device-cleanup.v1'
  cleaned_at_utc = (Get-Date).ToUniversalTime().ToString('o')
  out_dir = $OutDir
  port = $port
  server = [ordered]@{ pid = $serverPid; stopped = $false; already_absent = $false; identity_verified = $false }
  reverse = [ordered]@{ tunnel = "tcp:$port"; removed = $false; already_absent = $false; before = @(); after = @() }
  port_closed = $false
  forward_abstract_after = @()
  m0_processes_untouched = @()
  notes = @()
}

# 1. Stop only our loopback page server, after matching script + evidence dir.
$proc = Get-CimInstance Win32_Process -Filter "ProcessId=$serverPid" -ErrorAction SilentlyContinue
if (-not $proc) {
  $report.server.already_absent = $true
} else {
  $cmd = [string]$proc.CommandLine
  $identity = ($cmd -like '*m0_device_page_server.mjs*') -and ($cmd -like "*$(Split-Path -Leaf $OutDir)*")
  if (-not $identity) {
    throw "server pid $serverPid command line does not match this run; refusing to stop it"
  }
  $report.server.identity_verified = $true
  Stop-Process -Id $serverPid -Force -ErrorAction SilentlyContinue
  for ($i = 0; $i -lt 30; $i++) {
    if (-not (Get-Process -Id $serverPid -ErrorAction SilentlyContinue)) { break }
    Start-Sleep -Milliseconds 100
  }
  if (Get-Process -Id $serverPid -ErrorAction SilentlyContinue) {
    throw "server pid $serverPid did not stop"
  }
  $report.server.stopped = $true
}

# 2. Verify loopback port is closed.
try {
  $client = New-Object System.Net.Sockets.TcpClient
  $iar = $client.BeginConnect('127.0.0.1', $port, $null, $null)
  $connected = $iar.AsyncWaitHandle.WaitOne(300)
  $isOpen = $false
  if ($connected) {
    try { $client.EndConnect($iar); $isOpen = $client.Connected } catch { $isOpen = $false }
  }
  $client.Close()
  $report.port_closed = -not $isOpen
} catch {
  $report.port_closed = $true
}

# 3. Remove only the exact reverse mapping created by this run.
$revBefore = @(& $adb -d reverse --list 2>$null | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ -ne '' })
$report.reverse.before = @($revBefore | Where-Object { $_ -match "tcp:$port" })
$ours = @($revBefore | Where-Object { $_ -match "(^|\s)tcp:$port\s+tcp:$port(\s|$)" })
if ($ours.Count -gt 0) {
  & $adb -d reverse --remove "tcp:$port" | Out-Null
  $report.reverse.removed = $true
} else {
  $report.reverse.already_absent = $true
}
$revAfter = @(& $adb -d reverse --list 2>$null | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ -ne '' })
$report.reverse.after = @($revAfter | Where-Object { $_ -match "tcp:$port" })
if ($report.reverse.after.Count -ne 0) {
  throw "reverse tcp:$port still present after remove attempt"
}

# 4. Sanitized read-only check of forward tunnels and other M0 processes.
$fwd = @(& $adb -d forward --list 2>$null | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ -ne '' })
$report.forward_abstract_after = @($fwd | ForEach-Object {
  if ($_ -match '(localabstract:\S+)') { $Matches[1] } else { '(unparsed)' }
} | Sort-Object -Unique)
$m0 = @(Get-CimInstance Win32_Process -Filter "Name='touchweave-m0.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
  [ordered]@{ pid = [int]$_.ProcessId; path = [string]$_.ExecutablePath; command = [string]$_.CommandLine }
})
$report.m0_processes_untouched = $m0
$report.notes += 'Removed only this run server process and reverse mapping; other forwards, ADB, browsers, Mask and M0 processes were not touched.'
$outPath = Join-Path $OutDir 'cleanup.json'
[IO.File]::WriteAllText($outPath, ($report | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding($false)))
Write-Host ("CLEANUP server_stopped={0} port_closed={1} reverse_removed={2} reverse_absent={3} forward_abstract={4} report={5}" -f $report.server.stopped, $report.port_closed, $report.reverse.removed, $report.reverse.already_absent, ($report.forward_abstract_after -join ','), $outPath)
