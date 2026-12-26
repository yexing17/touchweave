# Test a copy of the delivered executable. No phone, active window or service required.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path $PSScriptRoot -Parent)
$testRoot = Join-Path $PWD ('bin\portable test ' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $testRoot
$exe = Join-Path $testRoot 'TouchWeave.exe'
Copy-Item -LiteralPath 'bin\portable\TouchWeave.exe' -Destination $exe
$asm = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes($exe))
$flags = [Reflection.BindingFlags]'NonPublic,Static'
$extract = $asm.GetType('Portable').GetMethod('PrepareFiles',$flags)
function Expand-TestRuntime { $extract.Invoke($null,@([string]$testRoot)) }
function Assert-Portable([bool]$result,[string]$message) {
    if (!$result) { throw $message }
    Write-Host "OK $message"
}
try {
    Assert-Portable ((($asm.GetManifestResourceNames() | Sort-Object) -join ',') -eq 'files.sha256,payload.zip') 'Only package and manifest embedded'
    $dir = Expand-TestRuntime
    $files = @(Get-ChildItem -LiteralPath $dir -Recurse -File)
    Assert-Portable ($files.Count -eq 40) '40 payload files'
    Assert-Portable (!($files | Where-Object Name -Match 'touchweave-library|connection.json|profile.json|adbkey|\.log$|\.mp4$')) 'No personal data files'
    $vc = Join-Path $dir 'vcruntime140.dll'
    Assert-Portable ((Get-AuthenticodeSignature -LiteralPath $vc).Status -eq 'Valid') 'Signed VC runtime'
    $adb = Join-Path $dir 'assets\platform-tools\adb.exe'
    $version = & $adb version
    Assert-Portable ($LASTEXITCODE -eq 0 -and ($version -match '37\.0\.0').Count -gt 0) 'Bundled ADB runs'
    $server = Join-Path $dir 'assets\scrcpy-mask-server-v4.0'
    $original = (Get-FileHash -LiteralPath $server).Hash
    $stamp = (Get-Item -LiteralPath $server).LastWriteTimeUtc
    $again = Expand-TestRuntime
    Assert-Portable ($dir -eq $again -and (Get-Item -LiteralPath $server).LastWriteTimeUtc -eq $stamp) 'Cache reused'
    [IO.File]::WriteAllText($server,'corrupt')
    $null = Expand-TestRuntime
    Assert-Portable ((Get-FileHash -LiteralPath $server).Hash -eq $original) 'Corrupt server recovered'
    $extra = Join-Path $dir 'unlisted.dll'
    [IO.File]::WriteAllText($extra,'test')
    $null = Expand-TestRuntime
    Assert-Portable (!(Test-Path -LiteralPath $extra)) 'Unexpected file isolated'
    $profile = $asm.GetType('SampleProfiles').GetMethod('Classic').Invoke($null,@())
    Assert-Portable ($profile.Targets.Count -eq 8 -and $profile.Bindings['reset.press'] -eq 'keyboard:R' -and $profile.Bindings['skill.press'] -eq 'keyboard:Menu') 'QWE includes R and Alt'
} finally {
    Remove-Item -LiteralPath $testRoot -Recurse -Force
}
