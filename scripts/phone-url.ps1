# Prints the address to open HostelHisab on a phone on the same Wi-Fi (the PC's IP can change).
$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254*" -and $_.InterfaceAlias -notmatch "vEthernet|WSL|Docker" } | Select-Object -First 1).IPAddress
"Laptop: http://localhost:8000"
"Phone:  http://$($ip):8000"
