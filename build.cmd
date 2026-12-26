@echo off
setlocal
pushd "%~dp0"
if not exist bin mkdir bin
set "CSC=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=%SystemRoot%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
set "FLAGS=/nologo /codepage:65001 /optimize+ /r:System.Net.Http.dll /r:System.Web.Extensions.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll"
set "CORE=Core\StrictJson.cs Core\Model.cs Core\Calibration.cs Core\LocalProfile.cs Core\Runtime.cs Core\Sharing.cs Core\Library.cs Core\Import.cs Core\Legacy.cs Core\Samples.cs TouchEvent.cs"
if /i "%~1"=="portable" goto portable
"%CSC%" %FLAGS% /target:winexe /out:bin\TouchWeave.exe %CORE% Controls.cs Mask.cs TouchWeaveWindow.cs || exit /b 1
"%CSC%" %FLAGS% /target:winexe /out:bin\SpeedKeys.exe Controls.cs Mask.cs TouchEvent.cs Window.cs || exit /b 1
if /i not "%~1"=="test" exit /b 0
"%CSC%" %FLAGS% /target:exe /main:Tests /out:bin\Tests.exe Controls.cs Mask.cs TouchEvent.cs Window.cs Tests.cs || exit /b 1
"%CSC%" %FLAGS% /target:exe /out:bin\SpecTests.exe %CORE% SpecTests.cs || exit /b 1
"%CSC%" %FLAGS% /target:exe /main:UiTests /out:bin\UiTests.exe %CORE% Controls.cs Mask.cs TouchWeaveWindow.cs UiTests.cs || exit /b 1
bin\Tests.exe || exit /b 1
bin\SpecTests.exe || exit /b 1
bin\UiTests.exe || exit /b 1
exit /b %errorlevel%

:portable
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0Packaging\Prepare.ps1" || exit /b 1
"%CSC%" %FLAGS% /target:winexe /platform:x64 /main:Portable /out:bin\portable\TouchWeave.exe /r:System.IO.Compression.dll /resource:bin\portable-input\payload.zip,payload.zip /resource:bin\portable-input\files.sha256,files.sha256 %CORE% Controls.cs Mask.cs TouchWeaveWindow.cs Packaging\Portable.cs || exit /b 1
powershell.exe -NoProfile -Command "Get-FileHash -Algorithm SHA256 -LiteralPath 'bin\portable\TouchWeave.exe' | Format-List"
