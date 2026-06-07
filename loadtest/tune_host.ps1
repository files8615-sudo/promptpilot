# tune_host.ps1
# Requires Administrative privileges to modify registry settings.

Write-Host "--- Windows Load Test Tuning Utility ---" -ForegroundColor Cyan

$admin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (!$admin) {
    Write-Error "This script must be run as an Administrator to modify registry settings."
    exit 1
}

# 1. Increase MaxUserPort (Ephemeral Ports)
# Default is often 5000, which is too low for 2000+ VUs making multiple connections.
$maxUserPortPath = "HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"
$maxUserPortName = "MaxUserPort"
$maxUserPortValue = 65534

Write-Host "Setting MaxUserPort to $maxUserPortValue..."
if (Test-Path $maxUserPortPath) {
    Set-ItemProperty -Path $maxUserPortPath -Name $maxUserPortName -Value $maxUserPortValue -Type DWord
}

# 2. Decrease TcpTimedWaitDelay
# Reduces the time a connection stays in TIME_WAIT state, freeing up ports faster.
$tcpDelayName = "TcpTimedWaitDelay"
$tcpDelayValue = 30 # Seconds (minimum recommended)

Write-Host "Setting TcpTimedWaitDelay to $tcpDelayValue..."
Set-ItemProperty -Path $maxUserPortPath -Name $tcpDelayName -Value $tcpDelayValue -Type DWord

# 3. Increase MaxFreeTcbs and MaxHashTableSize (Optional but recommended for high PPS)
# These help the stack handle a larger number of concurrent TCBs.
Set-ItemProperty -Path $maxUserPortPath -Name "MaxFreeTcbs" -Value 65536 -Type DWord
Set-ItemProperty -Path $maxUserPortPath -Name "MaxHashTableSize" -Value 2048 -Type DWord

Write-Host "Tuning complete. A REBOOT IS RECOMMENDED for these registry changes to take full effect." -ForegroundColor Yellow
Write-Host "Note: For local testing, ensure Docker Desktop has sufficient CPU/Memory limits configured."
