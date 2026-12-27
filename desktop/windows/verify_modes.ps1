param([Parameter(Mandatory=$true)][string]$Exe,[string]$OutputDir,[switch]$Normal,[int]$AudioUsb=0,[ValidateSet('Stop','Back','Revoke')][string]$AudioTest='Stop')
if ($AudioUsb -ne 0 -and ($Normal -or $OutputDir -or $AudioUsb -lt 1)){throw 'invalid USB preview test options'}
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Drawing
Add-Type @'
using System;
using System.Runtime.InteropServices;
public class TwModeWindow {
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h,out uint pid);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int cmd);
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
 [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h,uint msg,IntPtr w,IntPtr l);
 public static bool Check(IntPtr h,uint id){uint pid;GetWindowThreadProcessId(h,out pid);return pid==id && h==GetForegroundWindow();}
}
'@
$Exe=(Resolve-Path $Exe).Path
$session='exp'+[guid]::NewGuid().ToString('N').Substring(0,12)
$started=Get-Date
if ($Normal) { $proc=Start-Process -FilePath $Exe -PassThru } elseif ($AudioUsb) { $proc=Start-Process -FilePath $Exe -ArgumentList @('--diagnostics',$session) -PassThru } else { $proc=Start-Process -FilePath $Exe -ArgumentList @('--diagnostics',$session,'--offline') -PassThru }
function Invoke-TwCli([string]$arg) { $resp=(& $Exe --cli $session --timeout-ms 5000 $arg | ConvertFrom-Json); if(!$resp.ok){throw ('CLI '+$resp.error.code)}; return $resp.data }
function Get-TwOwn {
 $script:h=[TwModeWindow]::GetForegroundWindow(); $id=[uint32]0;[void][TwModeWindow]::GetWindowThreadProcessId($script:h,[ref]$id)
 if($id -eq 0){return $false}
 if($id -ne $proc.Id) {
   $c=Get-CimInstance Win32_Process -Filter "ProcessId = $id"
   if(!$c -or $c.ParentProcessId -ne $proc.Id -or $c.Name -ne 'touchweave-m0.exe' -or $c.CreationDate -lt $started.AddSeconds(-1)){return $false}
 }
 $script:owner=$id
 try {
    $script:root=[System.Windows.Automation.AutomationElement]::FromHandle($script:h)
    return ($script:root.Current.Name -like '*TouchWeave*' -and [TwModeWindow]::Check($script:h,$script:owner))
 } catch [System.Management.Automation.MethodInvocationException] { return $false }
 catch [System.Windows.Automation.ElementNotAvailableException] { return $false }
}
function Wait-TwWindow([string]$mode) {
 $deadline=(Get-Date).AddSeconds(11)
 do { Start-Sleep -Milliseconds 160; if($proc.HasExited){throw ('unexpected exit '+$proc.ExitCode)}
   if((Get-TwOwn) -and $root.Current.Name.Contains($mode)) {Start-Sleep -Milliseconds 360;return}
 }while((Get-Date) -lt $deadline)
 throw ('not active '+$mode)
}
function Invoke-TwButton([string]$name) {
 $deadline=(Get-Date).AddSeconds(4)
 do { $c=[System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::NameProperty,$name)
   $btn=$root.FindFirst([System.Windows.Automation.TreeScope]::Descendants,$c)
   if($btn -and $btn.Current.IsEnabled -and $btn.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button){break}
   Start-Sleep -Milliseconds 50
 }while((Get-Date) -lt $deadline)
 if(!$btn -or !$btn.Current.IsEnabled -or ![TwModeWindow]::Check($h,$owner)){throw ('button unavailable '+$name)}
 $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
 Start-Sleep -Milliseconds 240
}
function Get-TwAudioText {
 if (![TwModeWindow]::Check($h,$owner)){throw 'test window lost focus'}
 $elements=$root.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
 return (($elements | ForEach-Object {$_.Current.Name}) -join '|')
}
function Wait-TwAudio([string]$pattern,[int]$seconds=6) {
 $end=(Get-Date).AddSeconds($seconds)
 do {
  $text=Get-TwAudioText
  if($text -match $pattern){return}
  if($text -match '正在检查音频设备|请在手机确认目标应用|已授权，等待声音|目前无可用声音|正在关闭…|已关闭'){if($previous -ne $Matches[0]){$previous=$Matches[0];Write-Output $previous}}
  if($text -match '已关闭|请先在手机安装|音频连接已结束|请在手机解锁|未收到授权|电脑输出无响应|音频格式或会话不匹配|没有可用的电脑音频输出'){throw $Matches[0]}
  Start-Sleep -Milliseconds 250
 }while((Get-Date) -lt $end)
 throw ('audio UI timeout '+$pattern)
}
try {
 if ($AudioUsb) {
  Wait-TwWindow '低延迟 · Vulkan'
  $d=Invoke-TwCli 'status'
  if($d.offline -or $d.instance.pid -ne $owner -or $d.state -ne 'home' -or $d.input_armed){throw 'wrong home'}
  $list=(Invoke-TwCli 'devices').devices
  if(!($list | Where-Object {$_.transport_id -eq "$AudioUsb" -and $_.connection -eq 'usb' -and $_.selectable})){throw 'USB not ready'}
  $r=(& $Exe --cli $session --timeout-ms 5000 select $AudioUsb | ConvertFrom-Json)
  if(!$r.ok -or !$r.data.readonly_preview){throw 'no preview'}
  Wait-TwAudio '电脑播放手机声音' 12
  $readyBy=(Get-Date).AddSeconds(10)
  do {
    Start-Sleep -Milliseconds 350
    $d=Invoke-TwCli 'status'
    if($d.input_armed -or $d.error){throw 'unsafe preview'}
  } while ((!$d.video.displayed_frame_ready -or !$d.environment.focused) -and (Get-Date) -lt $readyBy)
  if(!$d.video.displayed_frame_ready -or !$d.environment.focused -or $d.state -ne 'preview' -or $d.bitrate_mbps -ne 24 -or $d.requested.present_mode -ne 'immediate'){throw 'preview not focused or not ready'}
  Invoke-TwButton '电脑播放手机声音'
  Write-Output 'waiting for consent'
  Wait-TwAudio '播放中' 185
  Write-Output 'audio playing'
  if($AudioTest -ne 'Back') {
    Invoke-TwButton '音量 −'; Wait-TwAudio '60%'
    Invoke-TwButton '静音'; Wait-TwAudio '电脑已静音'
    Start-Sleep -Milliseconds 1000
    Invoke-TwButton '取消静音'; Invoke-TwButton '音量 +'; Wait-TwAudio '70%'
    Wait-TwAudio '播放中'
  }
  Start-Sleep -Milliseconds 4000
  $text=Get-TwAudioText
  if($text -notmatch '已播放 (\d+) 块 · 丢弃 (\d+) 块' -or [int]$Matches[1] -lt 100){throw 'insufficient completed blocks'}
  Write-Output ('completed='+$Matches[1]+' skipped='+$Matches[2])
  $live=Invoke-TwCli 'status'
  if($live.input_armed -or $live.state -ne 'preview' -or $live.video.painted_frames -le $d.video.painted_frames){throw 'preview stalled'}
  if($AudioTest -eq 'Stop'){Invoke-TwButton '关闭音频'; Wait-TwAudio '已关闭'}
  if($AudioTest -eq 'Revoke'){Write-Output 'waiting for user stop'; Wait-TwAudio '电脑播放手机声音' 60}
  if($AudioTest -ne 'Back'){
    $after=Invoke-TwCli 'status'
    if($after.input_armed -or $after.state -ne 'preview' -or !$after.video.displayed_frame_ready){throw 'preview lost'}
  }
  [void](Invoke-TwCli 'back');Start-Sleep -Milliseconds 650
  $d=Invoke-TwCli 'status';if($d.input_armed -or $d.state -ne 'home'){throw 'unsafe home'}
  Write-Output ('USB audio verified '+$AudioTest)
  return
 }
 $last=0
 foreach($mode in @('低延迟 · Vulkan','稳定模式','延后取帧 · DX12','低延迟 · Vulkan')){
  if ($last -gt 0) {Invoke-TwButton $mode}
  Wait-TwWindow $mode
  if ($Normal) { Write-Output ('normal window '+$mode);$last++;continue }
  $d=Invoke-TwCli 'status'
  if (!$d.offline -or $d.instance.pid -ne $owner -or $d.state -ne 'home' -or $d.input_armed){throw 'wrong home'}
  Write-Output ($mode+' '+$d.environment.backend+' '+$d.requested.present_mode+' late='+$d.requested.late_frame)
  if (($mode -like '*DX12') -ne $d.requested.late_frame -or ($mode -like '低延迟*') -ne ($d.requested.present_mode -eq 'immediate')){throw 'mode not applied'}
  if ($OutputDir -and [TwModeWindow]::Check($h,$owner)) {
    $rect=$root.Current.BoundingRectangle
    $bmp=[System.Drawing.Bitmap]::new([int]$rect.Width,[int]$rect.Height);$g=[System.Drawing.Graphics]::FromImage($bmp)
    try { $g.CopyFromScreen([int]$rect.Left,[int]$rect.Top,0,0,$bmp.Size);$bmp.Save((Join-Path $OutputDir "home$last.png"),[System.Drawing.Imaging.ImageFormat]::Png) } finally {$g.Dispose();$bmp.Dispose()}
  }
  Invoke-TwButton '打开演示';Start-Sleep -Milliseconds 380
  $d=Invoke-TwCli 'status'; if($d.input_armed -or !$d.video.displayed_frame_ready -or $d.generation -le $last){throw 'unsafe preview'}
  $last=$d.generation
  Invoke-TwButton '调整键位';$a=Invoke-TwCli 'capture';$hash=(Get-FileHash -LiteralPath $a.path -Algorithm SHA256).Hash
  Start-Sleep -Milliseconds 250;$b=Invoke-TwCli 'capture';if($a.frame_seq -ne $b.frame_seq -or $hash -ne (Get-FileHash -LiteralPath $b.path -Algorithm SHA256).Hash){throw 'freeze mismatch'}
  Invoke-TwButton '恢复直播';$c=Invoke-TwCli 'capture';if ($c.frame_seq -le $a.frame_seq){throw 'resume failed'}
  Invoke-TwButton '全屏';Invoke-TwButton '退出全屏';Invoke-TwButton '开始试键'
  if(!(Invoke-TwCli 'status').input_armed){throw 'offline arm failed'}
  if ($last -eq 4) {
   [void][TwModeWindow]::ShowWindow($h,6);Start-Sleep -Milliseconds 450
   if (![TwModeWindow]::IsIconic($h)){throw 'minimize failed'}
   [void][TwModeWindow]::ShowWindow($h,9);Start-Sleep -Milliseconds 400
   $r=Invoke-TwCli 'status';if($r.input_armed){throw 'auto armed'}
  }
  [void](Invoke-TwCli 'back');Start-Sleep -Milliseconds 400
  Write-Output ('preview verified '+$last+' freeze '+$a.frame_seq+' resume '+$c.frame_seq)
 }
} finally {
 if (!$proc.HasExited) {
    if(!$Normal) {& $Exe --cli $session --timeout-ms 4000 close | Out-Null}
    elseif((Get-TwOwn) -and [TwModeWindow]::Check($h,$owner)) { [void][TwModeWindow]::PostMessage($h,16,[IntPtr]::Zero,[IntPtr]::Zero) }
    if (!$proc.WaitForExit(6500)){Write-Warning 'test window still running'}
 }
}
