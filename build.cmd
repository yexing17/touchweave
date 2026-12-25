@echo off
setlocal
pushd "%~dp0"
if not exist bin mkdir bin
set "CSC=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=%SystemRoot%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
set "FLAGS=/nologo /codepage:65001 /optimize+ /r:System.Net.Http.dll /r:System.Web.Extensions.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll"
"%CSC%" %FLAGS% /target:winexe /out:bin\SpeedKeys.exe Controls.cs Mask.cs Window.cs || exit /b 1
if /i not "%~1"=="test" exit /b 0
"%CSC%" %FLAGS% /target:exe /main:Tests /out:bin\Tests.exe Controls.cs Mask.cs Window.cs Tests.cs || exit /b 1
bin\Tests.exe
exit /b %errorlevel%
