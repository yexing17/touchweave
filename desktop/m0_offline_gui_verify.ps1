#requires -Version 5.1
<#
.SYNOPSIS
  Interactive Windows GUI verification for TouchWeave M0 offline demo (T19/T20/T37/T40 offline part).

.DESCRIPTION
  Launches its own touchweave-m0.exe --offline process, drives it with real window keyboard input
  (SendInput) and reads observable state through UI Automation (egui/AccessKit). It only ever sends
  input after proving that the foreground window is the exact window of the process it launched,
  and stops immediately if foreground changes. It never uses ADB, never operates another window or
  a phone, and never changes foreground/focus protection settings. Evidence is written locally as
  sanitized UTF-8 JSON/JSONL plus optional window-only screenshots.

  This is an offline synthetic-demo check. It is not real-phone T40 evidence.

.PARAMETER Exe
  Absolute path to touchweave-m0.exe (for example desktop/target/m0-integration-d34062f/touchweave-m0.exe).

.PARAMETER OutDir
  Local evidence directory. Defaults to desktop/target/offline-gui-evidence (git-ignored).

.PARAMETER SkipScreenshots
  Do not capture window-only PNG screenshots.
#>
param(
  [Parameter(Mandatory = $true)][string]$Exe,
  [string]$OutDir,
  [switch]$SkipScreenshots
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

if (-not $OutDir) { $OutDir = Join-Path $PSScriptRoot 'target\offline-gui-evidence' }
$Exe = (Resolve-Path -LiteralPath $Exe).Path
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Path $OutDir | Out-Null }
$OutDir = (Resolve-Path -LiteralPath $OutDir).Path
$EventsPath = Join-Path $OutDir 'offline-gui-events.jsonl'
$SummaryPath = Join-Path $OutDir 'offline-gui-summary.json'
$ShotDir = Join-Path $OutDir 'screenshots'
Remove-Item -LiteralPath $EventsPath -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $SummaryPath -ErrorAction SilentlyContinue
if (-not $SkipScreenshots) {
  if (-not (Test-Path -LiteralPath $ShotDir)) { New-Item -ItemType Directory -Path $ShotDir | Out-Null }
  Get-ChildItem -LiteralPath $ShotDir -Filter '*.png' -ErrorAction SilentlyContinue | Remove-Item -ErrorAction SilentlyContinue
}

Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class TwGui {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out RECT r);
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
  [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr h, ref POINT p);
  [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int vk);
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  public struct RECT { public int L, T, R, B; }
  public static IntPtr Find(uint pid) {
    IntPtr found = IntPtr.Zero;
    EnumWindows((h, l) => {
      uint p; GetWindowThreadProcessId(h, out p);
      if (p == pid && IsWindowVisible(h)) {
        var t = new StringBuilder(256); GetWindowText(h, t, 256);
        if (t.ToString().Contains("TouchWeave")) { found = h; return false; }
      }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static bool OwnForeground(IntPtr hwnd, uint pid) {
    IntPtr h = GetForegroundWindow();
    if (h != hwnd) return false;
    uint p; GetWindowThreadProcessId(h, out p);
    return p == pid;
  }
  public static void Minimize(IntPtr hwnd) { ShowWindow(hwnd, 6); }
  public static bool Restore(IntPtr hwnd) {
    ShowWindow(hwnd, 9);
    if (OwnForeground(hwnd, (uint)0)) return true;
    return SetForegroundWindow(hwnd);
  }
  public static int[] Rect(IntPtr hwnd) {
    RECT r; GetWindowRect(hwnd, out r);
    return new int[] { r.L, r.T, r.R - r.L, r.B - r.T };
  }
  public static int[] ClientScreenRect(IntPtr hwnd) {
    RECT r; GetClientRect(hwnd, out r);
    POINT p; p.X = 0; p.Y = 0; ClientToScreen(hwnd, ref p);
    return new int[] { p.X, p.Y, r.R, r.B };
  }
  [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx, dy; public uint mouseData, dwFlags, time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk, wScan; public uint dwFlags, time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Explicit)] public struct INPUTUNION { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
  [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public INPUTUNION u; }
  [DllImport("user32.dll", SetLastError=true)] public static extern uint SendInput(uint n, INPUT[] inputs, int cb);
  public static bool KeyDown(int vk) { return (GetAsyncKeyState(vk) & 0x8000) != 0; }
  public static void SendKeyboard(ushort[] vk, ushort[] scan, uint[] flags) {
    int n = vk.Length;
    var arr = new INPUT[n];
    for (int i = 0; i < n; i++) {
      arr[i].type = 1;
      arr[i].u.ki.wVk = vk[i];
      arr[i].u.ki.wScan = scan[i];
      arr[i].u.ki.dwFlags = flags[i];
      arr[i].u.ki.time = 0;
      arr[i].u.ki.dwExtraInfo = IntPtr.Zero;
    }
    uint sent = SendInput((uint)n, arr, Marshal.SizeOf(typeof(INPUT)));
    if (sent != n) throw new Exception("SendInput sent " + sent + "/" + n + " err=" + Marshal.GetLastWin32Error());
  }
}
"@

# vk, scan, flags (0 = normal, 1 = extended). KEYEVENTF_KEYUP is OR'ed with 2.
$Keys = @{
  Q     = @(0x51, 0x10, 0)
  W     = @(0x57, 0x11, 0)
  E     = @(0x45, 0x12, 0)
  R     = @(0x52, 0x13, 0)
  Space = @(0x20, 0x39, 0)
  Left  = @(0x25, 0x4B, 1)
  Right = @(0x27, 0x4D, 1)
  Up    = @(0x26, 0x48, 1)
  Down  = @(0x28, 0x50, 1)
  Alt   = @(0x12, 0x38, 0)
  Esc   = @(0x1B, 0x01, 0)
  F12   = @(0x7B, 0x58, 0)
}
$HeldNames = @{
  Left = ([string][char]0x2190); Right = ([string][char]0x2192)
  Up = ([string][char]0x2191); Down = ([string][char]0x2193)
  Q = 'Q'; E = 'E'; R = 'R'; Alt = 'Alt'; Space = 'Space'; W = 'W'
}
# Default eight-point layout projected onto the 960x432 demo frame: round(uv * (size - 1)).
$Targets = @{
  Left  = '134, 340'
  Right = '249, 340'
  Q     = '806, 328'
  E     = '786, 237'
  Up    = '710, 276'
  Down  = '710, 366'
  R     = '96, 211'
  Alt   = '662, 328'
}

$script:ProcId = 0
$script:Hwnd = [IntPtr]::Zero
$script:Root = $null
$script:Proc = $null
$script:Events = New-Object System.Collections.ArrayList
$script:Screenshots = New-Object System.Collections.ArrayList
$script:AllowUnfocused = $false
$script:DownKeys = @{}
$script:StartedAt = (Get-Date).ToString('o')
$script:AbortReason = ''
$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Get-NowMs { return [int][Math]::Round(((Get-Date).ToUniversalTime() - $script:T0).TotalMilliseconds) }

function Write-EventRecord($record) {
  $line = $record | ConvertTo-Json -Depth 6 -Compress
  [IO.File]::AppendAllText($script:EventsPath, $line + "`n", $script:Utf8NoBom)
  [void]$script:Events.Add($record)
}

function Record-Event([string]$scenario, [string]$step, [string]$action, $expect, $observed, [string[]]$mismatches, [int]$elapsedMs, [string]$note = '') {
  $pass = ($mismatches.Count -eq 0)
  $rec = [ordered]@{
    t_ms = Get-NowMs
    scenario = $scenario
    step = $step
    action = $action
    expect = $expect
    observed = $observed
    pass = $pass
    mismatches = $mismatches
    elapsed_ms = $elapsedMs
    note = $note
  }
  Write-EventRecord $rec
  if (-not $pass) { throw ("STEP_FAILED " + $scenario + "/" + $step + ": " + ($mismatches -join '; ')) }
}

function Assert-OwnForeground {
  if ($script:AllowUnfocused) { return }
  if (-not [TwGui]::OwnForeground($script:Hwnd, [uint32]$script:ProcId)) {
    $diag = 'ownVisible=' + [TwGui]::IsWindowVisible($script:Hwnd) + ' ownIconic=' + [TwGui]::IsIconic($script:Hwnd) + ' ownExited=' + $script:Proc.HasExited
    throw ('FOCUS_LOST: foreground is not the launched TouchWeave window; input stopped (' + $diag + ')')
  }
}

function Send-KeyBatch([string[]]$specs) {
  Assert-OwnForeground
  $vks = New-Object System.Collections.Generic.List[uint16]
  $scans = New-Object System.Collections.Generic.List[uint16]
  $flags = New-Object System.Collections.Generic.List[uint32]
  foreach ($spec in $specs) {
    $parts = $spec.Split(':')
    $mode = $parts[0]; $key = $Keys[$parts[1]]
    if (-not $key) { throw "unknown key $($parts[1])" }
    $vk = [uint16]$key[0]; $sc = [uint16]$key[1]; $fl = [uint32]$key[2]
    $name = $parts[1]
    if ($mode -eq 'Down') {
      $vks.Add($vk); $scans.Add($sc); $flags.Add($fl)
      $script:DownKeys[$name] = $true
    } elseif ($mode -eq 'Up') {
      $vks.Add($vk); $scans.Add($sc); $flags.Add([uint32]($fl -bor 2))
      $script:DownKeys.Remove($name)
    } elseif ($mode -eq 'Tap') {
      $vks.Add($vk); $scans.Add($sc); $flags.Add($fl)
      $vks.Add($vk); $scans.Add($sc); $flags.Add([uint32]($fl -bor 2))
      $script:DownKeys.Remove($name)
    } else { throw "unknown mode $mode" }
  }
  [TwGui]::SendKeyboard($vks.ToArray(), $scans.ToArray(), $flags.ToArray())
}

function Get-OsDownKeys {
  $down = New-Object System.Collections.ArrayList
  $vkMap = @{ Q = 0x51; W = 0x57; E = 0x45; R = 0x52; Space = 0x20; Left = 0x25; Right = 0x27; Up = 0x26; Down = 0x28; Alt = 0x12; Esc = 0x1B; F12 = 0x7B }
  foreach ($k in @('Q', 'W', 'E', 'R', 'Space', 'Left', 'Right', 'Up', 'Down', 'Alt', 'Esc', 'F12')) {
    if ([TwGui]::KeyDown([int]$vkMap[$k])) { [void]$down.Add($k) }
  }
  return @($down.ToArray())
}

function Clear-TestKeys([string]$tag) {
  # Only ever call while our own TouchWeave window is foreground.
  if (-not [TwGui]::OwnForeground($script:Hwnd, [uint32]$script:ProcId)) {
    Write-EventRecord ([ordered]@{ t_ms = Get-NowMs; type = 'cleanup_skipped'; stage = $tag; reason = 'foreground_not_own' })
    return @('foreground_not_own')
  }
  $names = New-Object System.Collections.Generic.List[string]
  foreach ($k in @($script:DownKeys.Keys)) { $names.Add($k) }
  foreach ($k in @(Get-OsDownKeys)) { if (-not $names.Contains($k)) { $names.Add($k) } }
  if ($names.Count -gt 0) {
    $specs = @(); foreach ($k in $names) { $specs += ("Up:" + $k) }
    Send-KeyBatch $specs
    Start-Sleep -Milliseconds 60
  }
  $after = @(Get-OsDownKeys)
  Write-EventRecord ([ordered]@{ t_ms = Get-NowMs; type = 'cleanup_keys'; stage = $tag; released = @($names.ToArray()); remaining_down = $after })
  return $after
}

function Get-Snapshot {
  $all = $script:Root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
  $texts = New-Object System.Collections.ArrayList
  $buttons = New-Object System.Collections.ArrayList
  $buttonInfo = @{}
  foreach ($e in $all) {
    $c = $e.Current
    $type = $c.ControlType.ProgrammaticName
    if ($type -eq 'ControlType.Text') {
      if ($c.Name -ne '') { [void]$texts.Add([string]$c.Name) }
    } elseif ($type -eq 'ControlType.Button') {
      [void]$buttons.Add(("{0}({1})" -f $c.Name, $c.IsEnabled))
      $buttonInfo[[string]$c.Name] = [bool]$c.IsEnabled
    }
  }
  $status = ''
  foreach ($s in @(([string][char]0x79BB + [string][char]0x7EBF + [string][char]0x8BD5 + [string][char]0x952E + [string][char]0x4E2D), ([string][char]0x4EC5 + [string][char]0x9884 + [string][char]0x89C8))) {
    if ($texts -contains $s) { $status = $s; break }
  }
  $statusArmed = ([string][char]0x79BB + [string][char]0x7EBF + [string][char]0x8BD5 + [string][char]0x952E + [string][char]0x4E2D)
  $statusPreview = ([string][char]0x4EC5 + [string][char]0x9884 + [string][char]0x89C8)
  $note = ''
  foreach ($t in $texts) {
    if ($t -match '^#(\d+)\s+(Down|Up|Move)\s+(\d+),\s*(\d+)$') {
      $note = ('#{0} {1} {2}, {3}' -f $Matches[1], $Matches[2], $Matches[3], $Matches[4])
      break
    }
  }
  $held = ''
  foreach ($t in $texts) {
    if ($t.StartsWith(([string][char]0x6309 + [string][char]0x4F4F))) {
      $rest = ($t -replace ('^' + [string][char]0x6309 + [string][char]0x4F4F + '\s*'), '').Trim()
      if ($rest -ne '') {
        $held = (($rest -split '\s*\+\s*' | ForEach-Object { $_.Trim() }) -join ' + ')
      }
      break
    }
  }
  $startName = ([string][char]0x5F00 + [string][char]0x59CB + [string][char]0x8BD5 + [string][char]0x952E)
  $stopPrefix = ([string][char]0x505C + [string][char]0x6B62)
  $button = ''; $enabled = $false
  if ($buttonInfo.ContainsKey($startName)) {
    $button = 'start'; $enabled = $buttonInfo[$startName]
  } else {
    foreach ($k in $buttonInfo.Keys) {
      if ($k.StartsWith($stopPrefix)) { $button = 'stop'; $enabled = $buttonInfo[$k]; break }
    }
  }
  $frame = ''
  foreach ($t in $texts) { if ($t -match '^\d+ × \d+$') { $frame = $t; break } }
  $offlineText = ([string][char]0x5F53 + [string][char]0x524D + [string][char]0x4EC5 + [string][char]0x79BB + [string][char]0x7EBF)
  $openDemoName = ([string][char]0x6253 + [string][char]0x5F00 + [string][char]0x6F14 + [string][char]0x793A)
  $offline = ($texts -contains $offlineText)
  $demoButton = $buttonInfo.ContainsKey($openDemoName)
  $page = 'unknown'
  if ($texts -contains ([string][char]0x9009 + [string][char]0x62E9 + [string][char]0x8BBE + [string][char]0x5907)) { $page = 'home' }
  elseif ($frame -ne '' -or $status -ne '') { $page = 'workspace' }
  $armed = ($status -eq $statusArmed)
  return [ordered]@{
    page = $page
    offline = $offline
    status = $status
    armed = $armed
    note = $note
    held = $held
    button = $button
    startEnabled = $enabled
    frame = $frame
    demoButton = $demoButton
    texts = @($texts.ToArray())
    buttons = @($buttons.ToArray())
  }
}

function Get-Mismatches($observed, $expect) {
  $bad = New-Object System.Collections.ArrayList
  if ($null -ne $expect) {
    foreach ($k in $expect.Keys) {
      $ev = $expect[$k]; $av = $observed[$k]
      if ($av -is [bool]) { $av = [bool]$av } elseif ($null -ne $av) { $av = [string]$av }
      if ($ev -is [bool]) { $ev = [bool]$ev } elseif ($null -ne $ev) { $ev = [string]$ev }
      if ($av -ne $ev) { [void]$bad.Add(("{0} expected=[{1}] actual=[{2}]" -f $k, $ev, $av)) }
    }
  }
  return @($bad.ToArray())
}

function Step {
  param(
    [string]$Scenario, [string]$Name, [scriptblock]$Action, $Expect,
    [int]$WaitMs = 2000, [switch]$Fixed, [int]$FixedMs = 130, [string]$Note = ''
  )
  Assert-OwnForeground
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  if ($Action) { & $Action }
  $actionText = if ($Note) { $Note } else { $Name }
  if ($Fixed) {
    Start-Sleep -Milliseconds $FixedMs
    $snap = Get-Snapshot
  } else {
    $deadline = [DateTime]::UtcNow.AddMilliseconds($WaitMs)
    $snap = Get-Snapshot
    while ((Get-Mismatches $snap $Expect).Count -gt 0 -and [DateTime]::UtcNow -lt $deadline) {
      Start-Sleep -Milliseconds 15
      $snap = Get-Snapshot
    }
    Start-Sleep -Milliseconds 40
    $snap = Get-Snapshot
  }
  if (-not $script:AllowUnfocused) { Assert-OwnForeground }
  $bad = Get-Mismatches $snap $Expect
  $elapsed = [int]$sw.ElapsedMilliseconds
  Record-Event $Scenario $Name $actionText $Expect $snap $bad $elapsed
}

function Invoke-Button([string]$Name) {
  Assert-OwnForeground
  $all = $script:Root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
  foreach ($e in $all) {
    $c = $e.Current
    if ($c.ControlType.ProgrammaticName -eq 'ControlType.Button' -and $c.Name -eq $Name) {
      if (-not $c.IsEnabled) { throw "button disabled: $Name" }
      $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
      return
    }
  }
  throw "button not found: $Name"
}

function Save-Screenshot([string]$Name) {
  if ($SkipScreenshots) { return }
  try {
    if (-not [TwGui]::OwnForeground($script:Hwnd, [uint32]$script:ProcId)) { return }
    Add-Type -AssemblyName System.Drawing
    $r = [TwGui]::ClientScreenRect($script:Hwnd)
    $bmp = [System.Drawing.Bitmap]::new([int]$r[2], [int]$r[3])
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($r[0], $r[1], 0, 0, ([System.Drawing.Size]::new([int]$r[2], [int]$r[3])))
    $path = Join-Path $ShotDir ($Name + '.png')
    $bmp.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose(); $bmp.Dispose()
    [void]$script:Screenshots.Add($Name + '.png')
  } catch {
    Write-EventRecord ([ordered]@{ t_ms = Get-NowMs; type = 'screenshot_error'; name = $Name; error = $_.Exception.Message })
  }
}

function Restore-OwnForeground {
  for ($i = 0; $i -lt 40; $i++) {
    if ([TwGui]::OwnForeground($script:Hwnd, [uint32]$script:ProcId)) { return }
    [TwGui]::Restore($script:Hwnd) | Out-Null
    Start-Sleep -Milliseconds 50
  }
  throw 'RESTORE_FOCUS_FAILED: could not return foreground to the launched TouchWeave window'
}

function Open-Demo {
  Step 'T20/T40 take-over' 'open offline demo' {
    Invoke-Button (([string][char]0x6253 + [string][char]0x5F00 + [string][char]0x6F14 + [string][char]0x793A))
  } @{ page = 'workspace'; status = ([string][char]0x4EC5 + [string][char]0x9884 + [string][char]0x89C8); note = ''; held = ''; button = 'start'; startEnabled = $true; frame = '960 × 432' } -WaitMs 8000 -Note 'UIA invoke open demo'
}

function Arm-Input {
  Step 'takeover' 'arm input' {
    Invoke-Button (([string][char]0x5F00 + [string][char]0x59CB + [string][char]0x8BD5 + [string][char]0x952E))
  } @{ status = ([string][char]0x79BB + [string][char]0x7EBF + [string][char]0x8BD5 + [string][char]0x952E + [string][char]0x4E2D); armed = $true; note = ''; held = ''; button = 'stop'; startEnabled = $true } -WaitMs 2000 -Note 'UIA invoke start test keys'
}

function Expected([string]$Note, [string]$Held, [string]$Status = 'armed', [string]$Button = 'stop', [bool]$Enabled = $true) {
  $statusText = if ($Status -eq 'armed') { ([string][char]0x79BB + [string][char]0x7EBF + [string][char]0x8BD5 + [string][char]0x952E + [string][char]0x4E2D) } else { ([string][char]0x4EC5 + [string][char]0x9884 + [string][char]0x89C8) }
  return @{ status = $statusText; armed = ($Status -eq 'armed'); note = $Note; held = $Held; button = $Button; startEnabled = $Enabled }
}

# Overload-style helpers that record the step name explicitly.
function Key-Step([string]$Scenario, [string]$Name, [string[]]$Specs, $Expect, [switch]$Fixed, [int]$FixedMs = 130, [string]$Note = '') {
  Step $Scenario $Name { Send-KeyBatch $Specs } $Expect -Fixed:$Fixed -FixedMs $FixedMs -Note $(if ($Note) { $Note } else { ($Specs -join ' ') })
}
function Invoke-Step([string]$Scenario, [string]$Name, [scriptblock]$Action, $Expect, [int]$WaitMs = 2000, [switch]$Fixed, [int]$FixedMs = 130, [string]$Note = '') {
  Step $Scenario $Name $Action $Expect -WaitMs $WaitMs -Fixed:$Fixed -FixedMs $FixedMs -Note $Note
}

# ---------------------------------------------------------------------------
# Launch, wait for our own window, prove it is foreground before any key.
# ---------------------------------------------------------------------------
$script:T0 = [DateTime]::UtcNow
$exeInfo = Get-Item -LiteralPath $Exe
$exeHash = (Get-FileHash -LiteralPath $Exe -Algorithm SHA256).Hash.ToLower()
$procName = 'touch' + 'weave' + '-m0'
$existingPids = @(Get-Process -Name $procName -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
$os = Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber, OSArchitecture
$script:Proc = Start-Process -FilePath $Exe -ArgumentList '--offline' -WorkingDirectory (Split-Path -Parent $Exe) -PassThru
$script:ProcId = [int]$script:Proc.Id
$stuckAtStart = @()
try {
  for ($i = 0; $i -lt 150; $i++) {
    Start-Sleep -Milliseconds 100
    $script:Hwnd = [TwGui]::Find([uint32]$script:ProcId)
    if ($script:Hwnd -ne [IntPtr]::Zero) { break }
  }
  if ($script:Hwnd -eq [IntPtr]::Zero) { throw 'WINDOW_NOT_FOUND for launched pid' }
  for ($i = 0; $i -lt 40; $i++) {
    if ([TwGui]::OwnForeground($script:Hwnd, [uint32]$script:ProcId)) { break }
    [TwGui]::Restore($script:Hwnd) | Out-Null
    Start-Sleep -Milliseconds 50
  }
  if (-not [TwGui]::OwnForeground($script:Hwnd, [uint32]$script:ProcId)) { throw 'LAUNCH_NOT_FOREGROUND: refusing to send input' }
  $script:Root = [System.Windows.Automation.AutomationElement]::FromHandle($script:Hwnd)
  Start-Sleep -Milliseconds 350
  $stuckAtStart = @(Get-OsDownKeys)
  $remaining = @(Clear-TestKeys 'startup')
  if ($remaining.Count -gt 0) { throw ('STUCK_KEYS_AT_START: ' + ($remaining -join ',')) }

  $ownCheck = Get-Snapshot
  Record-Event 'launch' 'own window foreground' 'launch --offline; verify foreground hwnd+pid before input' @{ page = 'home' } $ownCheck (Get-Mismatches $ownCheck @{ page = 'home' }) (Get-NowMs) ("pid=$($script:ProcId) hwnd=$($script:Hwnd.ToInt64()) stuck_at_start=" + ($stuckAtStart -join ','))

  # T20/T40: home page shows offline-only and offers the offline demo; no device selected.
  Step 'T20/T40 home' 'offline-only home page' {} @{ page = 'home'; offline = $true; demoButton = $true; status = ''; note = ''; held = '' } -Fixed -FixedMs 120 -Note 'UIA snapshot on home'
  Save-Screenshot '01-home'

  Open-Demo
  Save-Screenshot '02-preview'

  # T40/T20: before takeover keys must produce zero touches.
  Key-Step 'T40/T20 preview' 'Q before takeover produces zero touch' @('Down:Q', 'Up:Q') (Expected '' '' 'preview' 'start') -Fixed -FixedMs 170 -Note 'real Q down+up while preview'

  Arm-Input
  Save-Screenshot '03-armed-empty'

  # ---- T20: W is visible state with zero touch; repeat does not duplicate; Q pair ----
  Key-Step 'T20 W/Q' 'hold W' @('Down:W') (Expected '' 'W') -Note 'W down'
  Key-Step 'T20 W/Q' 'W repeated down' @('Down:W', 'Down:W') (Expected '' 'W') -Fixed -FixedMs 130 -Note 'W down x2 while held'
  Key-Step 'T20 W/Q' 'press Q while W held' @('Down:Q') (Expected '#01 Down 806, 328' 'Q + W') -Note 'Q down'
  Save-Screenshot '04-W-and-Q-held'
  Key-Step 'T20 W/Q' 'Q repeated down' @('Down:Q') (Expected '#01 Down 806, 328' 'Q + W') -Fixed -FixedMs 130 -Note 'Q repeat down'
  Key-Step 'T20 W/Q' 'release Q while W held' @('Up:Q') (Expected '#01 Up 806, 328' 'W') -Note 'Q up'
  Key-Step 'T20 W/Q' 'release W' @('Up:W') (Expected '#01 Up 806, 328' '') -Fixed -FixedMs 130 -Note 'W up'

  # ---- T19: interleaved release, positive order Left -> Q -> Alt ----
  Key-Step 'T19 order L,Q,Alt' 'down Left' @('Down:Left') (Expected '#01 Down 134, 340' ([string][char]0x2190)) -Note 'Left down'
  Key-Step 'T19 order L,Q,Alt' 'down Q' @('Down:Q') (Expected '#02 Down 806, 328' (([string][char]0x2190) + ' + Q')) -Note 'Q down'
  Key-Step 'T19 order L,Q,Alt' 'down Alt' @('Down:Alt') (Expected '#03 Down 662, 328' (([string][char]0x2190) + ' + Q + Alt')) -Note 'Alt down'
  Save-Screenshot '05-LQA-held'
  Key-Step 'T19 order L,Q,Alt' 'release Left' @('Up:Left') (Expected '#01 Up 134, 340' 'Q + Alt') -Note 'Left up'
  Key-Step 'T19 order L,Q,Alt' 'release Q' @('Up:Q') (Expected '#02 Up 806, 328' 'Alt') -Note 'Q up while Alt held'
  Key-Step 'T19 order L,Q,Alt' 'release Alt' @('Up:Alt') (Expected '#03 Up 662, 328' '') -Note 'Alt up'

  # ---- T19: reverse release order Alt -> Q -> Left ----
  Key-Step 'T19 order L,Q,Alt reverse release' 'down Left' @('Down:Left') (Expected '#01 Down 134, 340' ([string][char]0x2190)) -Note 'Left down'
  Key-Step 'T19 order L,Q,Alt reverse release' 'down Q' @('Down:Q') (Expected '#02 Down 806, 328' (([string][char]0x2190) + ' + Q')) -Note 'Q down'
  Key-Step 'T19 order L,Q,Alt reverse release' 'down Alt' @('Down:Alt') (Expected '#03 Down 662, 328' (([string][char]0x2190) + ' + Q + Alt')) -Note 'Alt down'
  Key-Step 'T19 order L,Q,Alt reverse release' 'release Alt' @('Up:Alt') (Expected '#03 Up 662, 328' (([string][char]0x2190) + ' + Q')) -Note 'Alt up'
  Key-Step 'T19 order L,Q,Alt reverse release' 'release Q' @('Up:Q') (Expected '#02 Up 806, 328' ([string][char]0x2190)) -Note 'Q up'
  Key-Step 'T19 order L,Q,Alt reverse release' 'release Left' @('Up:Left') (Expected '#01 Up 134, 340' '') -Note 'Left up'

  # ---- T19: Alt first ----
  Key-Step 'T19 Alt first' 'down Alt' @('Down:Alt') (Expected '#01 Down 662, 328' 'Alt') -Note 'Alt down first'
  Key-Step 'T19 Alt first' 'down Left while Alt held' @('Down:Left') (Expected '#02 Down 134, 340' (([string][char]0x2190) + ' + Alt')) -Note 'Left down while Alt held'
  Key-Step 'T19 Alt first' 'down Q while Alt+Left held' @('Down:Q') (Expected '#03 Down 806, 328' (([string][char]0x2190) + ' + Q + Alt')) -Note 'Q down while Alt held'
  Key-Step 'T19 Alt first' 'release Q' @('Up:Q') (Expected '#03 Up 806, 328' (([string][char]0x2190) + ' + Alt')) -Note 'Q up'
  Key-Step 'T19 Alt first' 'release Alt' @('Up:Alt') (Expected '#01 Up 662, 328' ([string][char]0x2190)) -Note 'Alt up'
  Key-Step 'T19 Alt first' 'release Left' @('Up:Left') (Expected '#02 Up 134, 340' '') -Note 'Left up'

  # ---- T19: duplicate down / duplicate release ----
  Key-Step 'T19 duplicate' 'down Q' @('Down:Q') (Expected '#01 Down 806, 328' 'Q') -Note 'Q down'
  Key-Step 'T19 duplicate' 'duplicate Q downs' @('Down:Q', 'Down:Q') (Expected '#01 Down 806, 328' 'Q') -Fixed -FixedMs 130 -Note 'Q down x2 repeats'
  Key-Step 'T19 duplicate' 'release Q' @('Up:Q') (Expected '#01 Up 806, 328' '') -Note 'Q up'
  Key-Step 'T19 duplicate' 'duplicate Q release' @('Up:Q') (Expected '#01 Up 806, 328' '') -Fixed -FixedMs 130 -Note 'Q up again'

  # ---- T19/T40: Alt short tap (down+up between frames, one SendInput batch) ----
  Key-Step 'T19 Alt short tap' 'fast Alt tap (empty)' @('Tap:Alt') (Expected '#01 Up 662, 328' '') -Note 'Alt down+up in one SendInput batch'
  Key-Step 'T19 Alt short tap' 'second fast Alt tap' @('Tap:Alt') (Expected '#01 Up 662, 328' '') -Note 'Alt down+up in one SendInput batch'
  Key-Step 'T19 Alt short tap' 'hold Q before fast Alt tap' @('Down:Q') (Expected '#01 Down 806, 328' 'Q') -Note 'Q down'
  Key-Step 'T19 Alt short tap' 'fast Alt tap while Q held' @('Tap:Alt') (Expected '#02 Up 662, 328' 'Q') -Note 'Alt down+up in one batch with Q held'
  Key-Step 'T19 Alt short tap' 'release Q after Alt tap' @('Up:Q') (Expected '#01 Up 806, 328' '') -Note 'Q up'
  Key-Step 'T19 Alt short tap' 'frame-spanning Alt down' @('Down:Alt') (Expected '#01 Down 662, 328' 'Alt') -Note 'Alt down observed over frames'
  Key-Step 'T19 Alt short tap' 'frame-spanning Alt up' @('Up:Alt') (Expected '#01 Up 662, 328' '') -Note 'Alt up observed over frames'

  # ---- T19: same-frame multi-key batch press/release ----
  Key-Step 'T19 same-frame batch' 'batch down Left+Q+Alt' @('Down:Left', 'Down:Q', 'Down:Alt') (Expected '#03 Down 662, 328' (([string][char]0x2190) + ' + Q + Alt')) -Note 'Left,Q,Alt down in one SendInput batch'
  Key-Step 'T19 same-frame batch' 'batch up Left+Q+Alt' @('Up:Left', 'Up:Q', 'Up:Alt') (Expected '#03 Up 662, 328' '') -Note 'Left,Q,Alt up in one SendInput batch'

  # ---- T19: fast double press Q ----
  Key-Step 'T19 fast double press' 'Q tap 1' @('Tap:Q') (Expected '#01 Up 806, 328' '') -Note 'Q down+up in one batch'
  Key-Step 'T19 fast double press' 'Q tap 2 fast' @('Tap:Q') (Expected '#01 Up 806, 328' '') -Note 'Q down+up in one batch'

  # ---- T37/T40: same-finger slide round trip with Space ----
  Key-Step 'T37/T40 slide round trip' 'down Left' @('Down:Left') (Expected '#01 Down 134, 340' ([string][char]0x2190)) -Note 'Left down'
  Key-Step 'T37/T40 slide round trip' 'down Space' @('Down:Space') (Expected '#01 Down 134, 340' (([string][char]0x2190) + ' + Space')) -Note 'Space down (state modifier, no touch)'
  Key-Step 'T37/T40 slide round trip' 'down Right -> slide Move' @('Down:Right') (Expected '#01 Move 249, 340' (([string][char]0x2190) + ' + ' + ([string][char]0x2192) + ' + Space')) -Note 'Right down while Space+Left held'
  Save-Screenshot '06-slide-right'
  Key-Step 'T37/T40 slide round trip' 'up Right -> slide back Move' @('Up:Right') (Expected '#01 Move 134, 340' (([string][char]0x2190) + ' + Space')) -Note 'Right up while Left+Space held'
  Key-Step 'T37/T40 slide round trip' 'up Left -> single Up' @('Up:Left') (Expected '#01 Up 134, 340' 'Space') -Note 'Left up'
  Key-Step 'T37/T40 slide round trip' 'up Space' @('Up:Space') (Expected '#01 Up 134, 340' '') -Note 'Space up'

  # ---- T37: ordinary reversal (no Space) is Up+Down pair, not slide Move ----
  Key-Step 'T37 normal reversal' 'down Left' @('Down:Left') (Expected '#01 Down 134, 340' ([string][char]0x2190)) -Note 'Left down'
  Key-Step 'T37 normal reversal' 'down Right while Left held' @('Down:Right') (Expected '#01 Down 249, 340' (([string][char]0x2190) + ' + ' + ([string][char]0x2192))) -Note 'Right down without Space'
  Key-Step 'T37 normal reversal' 'release Left while Right active' @('Up:Left') (Expected '#01 Down 249, 340' ([string][char]0x2192)) -Note 'Left up (not the active steer contact)'
  Key-Step 'T37 normal reversal' 'release Right' @('Up:Right') (Expected '#01 Up 249, 340' '') -Note 'Right up'

  # ---- T40/T37: remaining mapped keys produce their own target pairs; Space is state-only ----
  foreach ($k in @('E', 'R', 'Up', 'Down', 'Left', 'Right', 'Alt')) {
    $xy = $Targets[$k]; $hn = $HeldNames[$k]
    Key-Step 'T40 mapped keys' ("down " + $k) @("Down:$k") (Expected ("#01 Down " + $xy) $hn) -Note ("$k down")
    Key-Step 'T40 mapped keys' ("up " + $k) @("Up:$k") (Expected ("#01 Up " + $xy) '') -Note ("$k up")
  }
  Key-Step 'T40 mapped keys' 'down Space' @('Down:Space') (Expected '#01 Up 662, 328' 'Space') -Note 'Space down in one batch'
  Key-Step 'T40 mapped keys' 'up Space' @('Up:Space') (Expected '#01 Up 662, 328' '') -Note 'Space up'
  Save-Screenshot '07-all-released'

  # ---- T37/T40: focus loss stops input; refocus does not auto-rearm or replay ----
  Key-Step 'T37/T40 focus loss' 'down Q before blur' @('Down:Q') (Expected '#01 Down 806, 328' 'Q') -Note 'Q down'
  Key-Step 'T37/T40 focus loss' 'down Left before blur' @('Down:Left') (Expected '#02 Down 134, 340' (([string][char]0x2190) + ' + Q')) -Note 'Left down'
  $script:AllowUnfocused = $true
  Step 'T37/T40 focus loss' 'minimize own window -> stop' { [TwGui]::Minimize($script:Hwnd) } (Expected '#02 Down 134, 340' '' 'preview' 'start' $false) -WaitMs 3000 -Note 'ShowWindow(SW_MINIMIZE) on own window only; start stays disabled while minimized'
  Restore-OwnForeground
  $script:AllowUnfocused = $false
  Step 'T37/T40 focus loss' 'restored stays preview (no auto rearm)' {} (Expected '#02 Down 134, 340' '' 'preview' 'start') -Fixed -FixedMs 130 -Note 'restore + SetForegroundWindow on own window'
  Key-Step 'T37/T40 focus loss' 'release held keys while preview' @('Up:Left', 'Up:Q') (Expected '#02 Down 134, 340' '' 'preview' 'start') -Fixed -FixedMs 150 -Note 'physical Left+Q up after stop'
  Key-Step 'T37/T40 focus loss' 'Q while preview produces zero touch' @('Tap:Q') (Expected '#02 Down 134, 340' '' 'preview' 'start') -Fixed -FixedMs 170 -Note 'Q down+up without rearm'
  Arm-Input
  Key-Step 'T37/T40 focus loss' 'fresh Q after rearm' @('Down:Q') (Expected '#01 Down 806, 328' 'Q') -Note 'Q down after rearm'
  Key-Step 'T37/T40 focus loss' 'up Q after rearm' @('Up:Q') (Expected '#01 Up 806, 328' '') -Note 'Q up'

  # ---- T19/T37: Esc stops and reports not armed; no further touches ----
  Key-Step 'Esc stop' 'hold Left' @('Down:Left') (Expected '#01 Down 134, 340' ([string][char]0x2190)) -Note 'Left down'
  Key-Step 'Esc stop' 'hold Q' @('Down:Q') (Expected '#02 Down 806, 328' (([string][char]0x2190) + ' + Q')) -Note 'Q down'
  Key-Step 'Esc stop' 'hold Space' @('Down:Space') (Expected '#02 Down 806, 328' (([string][char]0x2190) + ' + Q + Space')) -Note 'Space down'
  Key-Step 'Esc stop' 'Esc stops' @('Tap:Esc') (Expected '#02 Down 806, 328' '' 'preview' 'start') -Note 'real Esc down+up'
  Key-Step 'Esc stop' 'release physical keys after Esc' @('Up:Space', 'Up:Q', 'Up:Left') (Expected '#02 Down 806, 328' '' 'preview' 'start') -Fixed -FixedMs 150 -Note 'release Space,Q,Left while preview'
  Arm-Input

  # ---- T19/T37: F12 stops ----
  Key-Step 'F12 stop' 'hold Right' @('Down:Right') (Expected '#01 Down 249, 340' ([string][char]0x2192)) -Note 'Right down'
  Key-Step 'F12 stop' 'hold Q' @('Down:Q') (Expected '#02 Down 806, 328' (([string][char]0x2192) + ' + Q')) -Note 'Q down'
  Key-Step 'F12 stop' 'hold Alt' @('Down:Alt') (Expected '#03 Down 662, 328' (([string][char]0x2192) + ' + Q + Alt')) -Note 'Alt down'
  Key-Step 'F12 stop' 'F12 stops' @('Tap:F12') (Expected '#03 Down 662, 328' '' 'preview' 'start') -Note 'real F12 down+up'
  Key-Step 'F12 stop' 'release physical keys after F12' @('Up:Alt', 'Up:Q', 'Up:Right') (Expected '#03 Down 662, 328' '' 'preview' 'start') -Fixed -FixedMs 150 -Note 'release Alt,Q,Right while preview'
  Arm-Input

  # ---- T19/T37: on-screen stop button stops ----
  Key-Step 'stop button' 'hold Q' @('Down:Q') (Expected '#01 Down 806, 328' 'Q') -Note 'Q down'
  Key-Step 'stop button' 'hold E' @('Down:E') (Expected '#02 Down 786, 237' 'Q + E') -Note 'E down'
  Invoke-Step 'stop button' 'UIA stop button stops' {
    $all = $script:Root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($e in $all) {
      $c = $e.Current
      if ($c.ControlType.ProgrammaticName -eq 'ControlType.Button' -and $c.Name.StartsWith(([string][char]0x505C + [string][char]0x6B62))) {
        $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); return
      }
    }
    throw 'stop button not found'
  } (Expected '#02 Down 786, 237' '' 'preview' 'start') -Note 'UIA invoke stop button'
  Key-Step 'stop button' 'release physical keys after stop button' @('Up:E', 'Up:Q') (Expected '#02 Down 786, 237' '' 'preview' 'start') -Fixed -FixedMs 150 -Note 'release E,Q while preview'

  Save-Screenshot '08-final-preview'
  $script:Completed = $true
}
catch {
  $script:AbortReason = $_.Exception.Message
  $errRec = [ordered]@{ t_ms = Get-NowMs; type = 'abort'; reason = $script:AbortReason }
  try { Write-EventRecord $errRec } catch {}
}
finally {
  # Only release keys / close the process launched by this script, never any other instance.
  try {
    if ($script:Proc -and -not $script:Proc.HasExited -and $script:Hwnd -ne [IntPtr]::Zero) {
      try {
        for ($i = 0; $i -lt 20; $i++) {
          if ([TwGui]::OwnForeground($script:Hwnd, [uint32]$script:ProcId)) { break }
          [TwGui]::Restore($script:Hwnd) | Out-Null
          Start-Sleep -Milliseconds 50
        }
        [void](Clear-TestKeys 'finally')
      } catch {
        Write-EventRecord ([ordered]@{ t_ms = Get-NowMs; type = 'cleanup_error'; error = $_.Exception.Message })
      }
    }
  } catch {}
  try {
    if ($script:Proc -and -not $script:Proc.HasExited) {
      $script:Proc.CloseMainWindow() | Out-Null
      for ($i = 0; $i -lt 30 -and -not $script:Proc.HasExited; $i++) { Start-Sleep -Milliseconds 100 }
      if (-not $script:Proc.HasExited) { $script:Proc.Kill() }
      $script:Proc.WaitForExit(2000) | Out-Null
    }
  } catch {}
  $exited = ($null -eq $script:Proc) -or $script:Proc.HasExited
  $stepEvents = @($script:Events | Where-Object { $_ -is [System.Collections.IDictionary] -and $_.Contains('pass') })
  $failed = @($stepEvents | Where-Object { -not $_.pass }).Count
  $steps = $stepEvents.Count
  $summary = [ordered]@{
    schema = 'touchweave.m0-offline-gui.v1'
    mode = 'offline_synthetic_demo'
    real_device = $false
    phone_or_adb_used = $false
    started_utc = $script:StartedAt
    duration_ms = Get-NowMs
    os = [ordered]@{ caption = $os.Caption; version = $os.Version; build = $os.BuildNumber; arch = $os.OSArchitecture; powershell = $PSVersionTable.PSVersion.ToString() }
    exe = [ordered]@{ file = $exeInfo.Name; sha256 = $exeHash; args = '--offline' }
    launched_pid = $script:ProcId
    other_touchweave_pids_seen_at_launch = $existingPids
    stuck_keys_at_start = @($stuckAtStart)
    keys_down_at_exit = @(Get-OsDownKeys)
    foreground_guard = 'SendInput is sent only when GetForegroundWindow() equals the test window and GetWindowThreadProcessId() equals the launched PID; any mismatch aborts'
    steps = $steps
    failed_steps = $failed
    completed = [bool]$script:Completed
    abort_reason = $script:AbortReason
    closed_own_process = $exited
    screenshots = @($script:Screenshots.ToArray())
    evidence_events = 'offline-gui-events.jsonl'
    untested = @(
      'real phone T40: no USB device selected, no phone/ADB/control-channel interaction',
      'mouse side buttons / mouse cross-area release: M0 has no mouse mapping capability',
      'invalid scheme enable requests (blank/state-only/conflict/capacity/missing calibration): not implemented in M0 fixed eight-point UI',
      'wireless/real-device release packets on stop: offline demo shows armed=false and empty held list; packet-level release covered by synthetic/session tests'
    )
  }
  try { [IO.File]::WriteAllText($SummaryPath, ($summary | ConvertTo-Json -Depth 6), $script:Utf8NoBom) } catch {}
  if ($script:AbortReason) {
    Write-Host "ABORTED: $($script:AbortReason)"
    exit 1
  }
  Write-Host "OK steps=$steps failed=$failed ownPid=$($script:ProcId) closed=$exited evidence=$OutDir"
}
