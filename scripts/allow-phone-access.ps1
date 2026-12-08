# One-time setup (run as Administrator) so phones on the SAME Wi-Fi can open HostelHisab.
# 1) marks the current Wi-Fi as Private (trusted home network)
# 2) allows incoming TCP 8000 on Private networks only (not on cafe/public Wi-Fi)
$ErrorActionPreference = "Stop"
Get-NetConnectionProfile | Where-Object { $_.NetworkCategory -eq "Public" -and $_.IPv4Connectivity -ne "Disconnected" } |
    ForEach-Object { Set-NetConnectionProfile -InterfaceIndex $_.InterfaceIndex -NetworkCategory Private; "Network '$($_.Name)' set to Private" }
if (-not (Get-NetFirewallRule -DisplayName "HostelHisab 8000" -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName "HostelHisab 8000" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private | Out-Null
}
"Firewall rule 'HostelHisab 8000' is active."
$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254*" -and $_.InterfaceAlias -notmatch "vEthernet|WSL|Docker" } | Select-Object -First 1).IPAddress
""
"Open on your phone (same Wi-Fi):  http://$($ip):8000"
""
Read-Host "Done. Press Enter to close"
