# Local, offline packaging. Only the pinned upstream ZIP and named files enter the payload.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path $PSScriptRoot -Parent)
Add-Type -AssemblyName System.IO.Compression.FileSystem
Add-Type -AssemblyName System.IO.Compression
$source = 'bin\mask-0.9.0-download\scrcpy-mask-windows-x64.zip'
$expected = '09f6b18753b89d47c01ec50ece8ef1a87ce1c597af83ce0e97bc4d322c8b1b62'
if (!(Test-Path -LiteralPath $source -PathType Leaf)) { throw "Place the Scrcpy Mask v0.9.0 Windows x64 ZIP at $source" }
$vc = $env:TOUCHWEAVE_VC_X64
if (!$vc) { $vc = 'bin\portable-input\vc-x64\vcruntime140.dll_amd64' }
if (!(Test-Path -LiteralPath $vc -PathType Leaf)) { throw 'Set TOUCHWEAVE_VC_X64 to the x64 Microsoft redistributable vcruntime140.dll.' }
$vc = (Resolve-Path -LiteralPath $vc).Path
$signature = Get-AuthenticodeSignature -LiteralPath $vc
$version = [Diagnostics.FileVersionInfo]::GetVersionInfo($vc)
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation,' -or $version.OriginalFilename -ne 'vcruntime140.dll' -or $version.FileMajorPart -ne 14) { throw 'Expected a signed Microsoft vcruntime140.dll.' }
$reader = [IO.BinaryReader]::new([IO.File]::OpenRead($vc))
try {
    $reader.BaseStream.Position = 60
    $reader.BaseStream.Position = $reader.ReadUInt32()
    if ($reader.ReadUInt32() -ne 0x4550 -or $reader.ReadUInt16() -ne 0x8664) { throw 'The VC runtime must be AMD64.' }
} finally { $reader.Dispose() }
$vcHash = (Get-FileHash -LiteralPath $vc).Hash
$null = New-Item -ItemType Directory -Force -Path 'bin\portable-input','bin\portable'
$zip = Join-Path $PWD 'bin\portable-input\payload.zip'
Copy-Item -LiteralPath $source -Destination $zip -Force
if ((Get-FileHash -LiteralPath $zip).Hash -ne $expected) { throw 'Unexpected SHA256 for Mask v0.9.0 Windows x64.' }
$archive = [IO.Compression.ZipFile]::Open($zip, [IO.Compression.ZipArchiveMode]::Update)
try {
    foreach ($item in @{'vcruntime140.dll'=$vc; 'LICENSE'='LICENSE'; 'THIRD_PARTY_NOTICES.md'='THIRD_PARTY_NOTICES.md'}.GetEnumerator()) {
        $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive,(Resolve-Path -LiteralPath $item.Value).Path,$item.Key)
    }
} finally { $archive.Dispose() }
$archive = [IO.Compression.ZipFile]::OpenRead($zip)
try {
    $lines = foreach ($entry in $archive.Entries) {
        $stream = $entry.Open()
        try { $hash = (Get-FileHash -InputStream $stream).Hash } finally { $stream.Dispose() }
        if ($entry.FullName -eq 'vcruntime140.dll' -and $hash -ne $vcHash) { throw 'VC runtime changed during packaging.' }
        "$hash  $($entry.FullName)"
    }
    $lines | Set-Content -Encoding ASCII -LiteralPath 'bin\portable-input\files.sha256'
    Write-Host "Embedded $($lines.Count) files, Mask 0.9.0, VC $($version.FileVersion) x64."
} finally { $archive.Dispose() }
