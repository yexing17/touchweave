# Only for the isolated lab build. Never select a handset. No system-wide input.
param([Parameter(Mandatory=$true)][string]$Exe,[Parameter(Mandatory=$true)][string]$Out,
      [ValidateSet('late','immediate','baseline')][string]$Mode='late')
if(Test-Path -LiteralPath $Out){throw 'output already exists'}
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @'
using System;
using System.Runtime.InteropServices;
public class OwnWindow36 {
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h,out uint pid);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int cmd);
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
 public static bool Check(IntPtr h,uint id){uint pid;GetWindowThreadProcessId(h,out pid);return pid==id && h==GetForegroundWindow();}
}
'@
$Exe=(Resolve-Path $Exe).Path
$session='c3'+[guid]::NewGuid().ToString('N').Substring(0,12)
$preset = 'vulkan-2'
$env:TW_LAB_LATE='0'
$env:TW_LAB_WAIT_MS='0'
$env:TW_LAB_MODE='auto_vsync'
$env:TW_LAB_FULL='0'
if ($Mode -eq 'late') { $preset='dx12-2'; $env:TW_LAB_LATE='1' }
if ($Mode -eq 'immediate') { $env:TW_LAB_MODE='immediate' }
$proc=Start-Process -FilePath $Exe -ArgumentList @('--offline','--diagnostics',$session,'--presentation',$preset) -PassThru
function Get-TwStatus { $resp=(& $Exe --cli $session --timeout-ms 4000 status | ConvertFrom-Json); if (!$resp.ok -or $resp.data.instance.pid -ne $proc.Id -or !$resp.data.offline) {throw 'not our demo'}; return $resp.data }
function Get-TwButton([string]$label) {
 $c=[System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::NameProperty,$label)
 $btn=$root.FindFirst([System.Windows.Automation.TreeScope]::Descendants,$c)
 if ($btn -and $btn.Current.IsEnabled -and $btn.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button) { return $btn }
}
function Invoke-Tw([string]$name){
 $deadline=[datetime]::UtcNow.AddSeconds(4)
 do { $btn=Get-TwButton $name; if($btn){break};Start-Sleep -Milliseconds 40 } while ([datetime]::UtcNow -lt $deadline)
 if (!$btn){throw ('missing button '+$name)}
 if (![OwnWindow36]::Check($h,$proc.Id)){throw 'not foreground'}
 $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
 Start-Sleep -Milliseconds 200
}
function Confirm-Tw([string]$step,[bool]$full,[string]$state) {
 $d=Get-TwStatus
 if ($d.environment.fullscreen -ne $full -or $d.state -ne $state -or $d.input_armed){throw ('unexpected '+$d.state+' full '+$d.environment.fullscreen+' at '+$step)}
 $event=[ordered]@{step=$step;fullscreen=$full;state=$state;focused=$d.environment.focused;session=$d.environment.session_class;generation=$d.generation;armed=$d.input_armed}
 $event | ConvertTo-Json -Compress | Tee-Object -FilePath $Out -Append
}
try {
 for($i=0;$i -lt 120;$i++){ $proc.Refresh();$h=$proc.MainWindowHandle; if ($h -ne [IntPtr]::Zero -and [OwnWindow36]::Check($h,$proc.Id)){break}; Start-Sleep -Milliseconds 50 }
 if (![OwnWindow36]::Check($h,$proc.Id)){throw 'not foreground'}
 $root=[System.Windows.Automation.AutomationElement]::FromHandle($h)
 Start-Sleep -Milliseconds 400
 Confirm-Tw 'home' $false 'home'
 Invoke-Tw '全屏';Confirm-Tw 'fullscreen-home' $true 'home'
 Invoke-Tw '退出全屏'; Confirm-Tw 'exit-home' $false 'home'
 Invoke-Tw '打开演示';Start-Sleep -Milliseconds 450;Confirm-Tw 'preview' $false 'preview'
 function Read-DemoFrame {
   $reply=(& $Exe --cli $session --timeout-ms 4500 capture | ConvertFrom-Json)
   if(!$reply.ok -or $reply.data.width -ne 2400 -or $reply.data.height -ne 1080){throw 'capture unavailable'}
   return [PSCustomObject]@{seq=$reply.data.frame_seq;pts=$reply.data.frame_pts_us;hash=(Get-FileHash -LiteralPath $reply.data.path -Algorithm SHA256).Hash;generation=$reply.data.generation}
 }
 $prev=Read-DemoFrame
 Invoke-Tw '调整键位'; $f1=Read-DemoFrame;Start-Sleep -Milliseconds 350;$f2=Read-DemoFrame
 if ($f1.seq -lt $prev.seq -or $f2.seq -ne $f1.seq -or $f1.hash -ne $f2.hash -or $f1.pts -ne $f2.pts -or !(Get-TwStatus).video.frozen) {throw 'freeze mismatch'}
 Invoke-Tw '恢复直播';Start-Sleep -Milliseconds 280; $live=Read-DemoFrame
 if ($live.seq -le $f1.seq -or $live.generation -ne $f1.generation -or $live.hash -eq $f1.hash) {throw 'resume failed'}
 [ordered]@{step='freeze';before=$prev.seq;frozen=$f1.seq;held=$f2.seq;resumed=$live.seq;hash_equal=$true} | ConvertTo-Json -Compress | Tee-Object -FilePath $Out -Append
 Invoke-Tw '全屏';Confirm-Tw 'fullscreen-preview' $true 'preview'
 Invoke-Tw '实验配置';Invoke-Tw '长边 ≤1600';Start-Sleep -Milliseconds 350;Confirm-Tw 'switched' $true 'preview'
 if ((Get-TwStatus).max_size -ne 1600) {throw 'preset not applied'}
 $new=Read-DemoFrame; if ($new.generation -le $live.generation) {throw 'stale generation'}
 Invoke-Tw '‹  设备';Confirm-Tw 'back-home' $true 'home'
 $reply=(& $Exe --cli $session --timeout-ms 4500 capture | ConvertFrom-Json);if($reply.ok -or $reply.error.code -ne 'no_displayed_frame'){throw 'residual image'}
 Invoke-Tw '退出全屏';Confirm-Tw 'exit-after-back' $false 'home'
 Invoke-Tw '打开演示';Start-Sleep -Milliseconds 450;Invoke-Tw '开始试键'
 if(!(Get-TwStatus).input_armed){throw 'demo arm failed'}
 [void][OwnWindow36]::ShowWindow($h,6);Start-Sleep -Milliseconds 550
 if (![OwnWindow36]::IsIconic($h)){throw 'minimize failed'}
 [void][OwnWindow36]::ShowWindow($h,9);Start-Sleep -Milliseconds 550;Confirm-Tw 'restore-disarmed' $false 'preview'
} finally {
 if (!$proc.HasExited){ & $Exe --cli $session --timeout-ms 4500 close | Out-Null; if (!$proc.WaitForExit(5500)){$proc.Kill();throw 'demo close timeout'} }
}
