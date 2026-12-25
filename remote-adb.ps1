# Run before Scrcpy Mask. Only use with an authorized SSH host and loopback-only forwarding.
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[A-Za-z0-9_][A-Za-z0-9_.@-]*$')][string]$Destination,
    [ValidateRange(1,65535)][int]$RemoteAdbPort=5037,
    [ValidateRange(1,65535)][int]$ControllerPort=27798,
    [switch]$CheckOnly
)
$ErrorActionPreference='Stop'
$sshArgs=@('-N','-o','ExitOnForwardFailure=yes','-o','ServerAliveInterval=15',
    '-L',"127.0.0.1:5037:127.0.0.1:$RemoteAdbPort",
    '-R',"127.0.0.1:${ControllerPort}:127.0.0.1:$ControllerPort",$Destination)
if ($CheckOnly) { $sshArgs=@('-G')+$sshArgs }
& "$env:SystemRoot\System32\OpenSSH\ssh.exe" @sshArgs
exit $LASTEXITCODE
