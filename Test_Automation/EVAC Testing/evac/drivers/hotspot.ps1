# PC mobile hotspot (Windows tethering API) for EVAC Testing. Prints one JSON line.
#   -Action status   state, SSID, passphrase, band, clients, the hotspot's IPv4 address
#   -Action start    apply EVAC_HS_SSID / EVAC_HS_PASSWORD / EVAC_HS_BAND (when set), then turn it on
#   -Action stop     turn it off
# The SSID and passphrase come in environment variables, so no quoting can break them.
param([ValidateSet("status", "start", "stop")][string]$Action = "status")
$ErrorActionPreference = "Stop"

function Out-Result($obj) { $obj | ConvertTo-Json -Compress -Depth 4; exit 0 }

try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime]
    $null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime]
    $methods = [System.WindowsRuntimeSystemExtensions].GetMethods()
    $asTaskOp = ($methods | Where-Object { $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
    $asTaskAction = ($methods | Where-Object { $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq "IAsyncAction" })[0]

    function Wait-Op($op, [Type]$type) {
        $task = $asTaskOp.MakeGenericMethod($type).Invoke($null, @($op))
        $null = $task.Wait(30000)
        return $task.Result
    }
    function Wait-Action($action) {
        $task = $asTaskAction.Invoke($null, @($action))
        $null = $task.Wait(30000)
    }

    $conn = [Windows.Networking.Connectivity.NetworkInformation]::GetInternetConnectionProfile()
    if ($null -eq $conn) {
        Out-Result @{ ok = $false; error = "no_internet"; message = "This PC has no internet connection to share, so Windows cannot start the mobile hotspot." }
    }
    $tm = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]
    $cap = $tm::GetTetheringCapabilityFromConnectionProfile($conn)
    if ("$cap" -ne "Enabled") {
        Out-Result @{ ok = $false; error = "not_capable"; message = "Windows reports the mobile hotspot as '$cap' for the connection '$($conn.ProfileName)'." }
    }
    $m = $tm::CreateFromConnectionProfile($conn)
    $resultType = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]

    if ($Action -eq "start") {
        $cfg = $m.GetCurrentAccessPointConfiguration()
        $changed = $false
        if ($env:EVAC_HS_SSID -and $cfg.Ssid -ne $env:EVAC_HS_SSID) { $cfg.Ssid = $env:EVAC_HS_SSID; $changed = $true }
        if ($env:EVAC_HS_PASSWORD -and $cfg.Passphrase -ne $env:EVAC_HS_PASSWORD) { $cfg.Passphrase = $env:EVAC_HS_PASSWORD; $changed = $true }
        if ($env:EVAC_HS_BAND) {
            $band = @{ "2.4" = "TwoPointFourGigahertz"; "5" = "FiveGigahertz"; "auto" = "Auto" }[$env:EVAC_HS_BAND]
            if ($band -and "$($cfg.Band)" -ne $band) {
                $cfg.Band = [Windows.Networking.NetworkOperators.TetheringWiFiBand]::$band; $changed = $true
            }
        }
        if ($changed) {
            if ("$($m.TetheringOperationalState)" -eq "On") {
                $null = Wait-Op ($m.StopTetheringAsync()) $resultType
            }
            Wait-Action ($m.ConfigureAccessPointAsync($cfg))
        }
        if ("$($m.TetheringOperationalState)" -ne "On") {
            $r = Wait-Op ($m.StartTetheringAsync()) $resultType
            if ("$($r.Status)" -ne "Success") {
                Out-Result @{ ok = $false; error = "start_failed"; message = "Windows refused to start the hotspot: $($r.Status) $($r.AdditionalErrorMessage)" }
            }
        }
    }
    elseif ($Action -eq "stop") {
        if ("$($m.TetheringOperationalState)" -eq "On") { $null = Wait-Op ($m.StopTetheringAsync()) $resultType }
    }

    $cfg = $m.GetCurrentAccessPointConfiguration()
    $clients = @()
    if ("$($m.TetheringOperationalState)" -eq "On") {
        foreach ($c in $m.GetTetheringClients()) {
            $clients += @{ mac = "$($c.MacAddress)"; names = @($c.HostNames | ForEach-Object { "$($_.DisplayName)" }) }
        }
    }
    $ip = ""
    try {
        $ip = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | Where-Object { $_.IPAddress -like "192.168.137.*" } |
            Select-Object -First 1).IPAddress
    } catch { }
    $band = ""
    try { $band = "$($cfg.Band)" } catch { }
    Out-Result @{ ok = $true; state = "$($m.TetheringOperationalState)"; ssid = "$($cfg.Ssid)"; password = "$($cfg.Passphrase)";
        band = $band; ip = "$ip"; clients = $clients; client_count = $m.ClientCount; uplink = "$($conn.ProfileName)" }
}
catch {
    Out-Result @{ ok = $false; error = "exception"; message = "$($_.Exception.Message)" }
}
