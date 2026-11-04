# Read-only Windows/Harmony connectivity report. Does not load .env or change settings.
[CmdletBinding()]
param(
    [ValidateRange(1, 65535)][int]$Port = 8000,
    [ValidatePattern('^[A-Za-z0-9_.:-]*$')][string]$DeviceId = '',
    [string]$HdcPath = 'D:\Huawei\DevEco Studio\sdk\default\openharmony\toolchains\hdc.exe'
)

$ErrorActionPreference = 'Stop'
$report = [ordered]@{
    timestamp = [DateTime]::UtcNow.ToString('o')
    read_only = $true
    port = $Port
    errors = @()
}

function Read-Hdc([string]$Arguments) {
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = New-Object System.Diagnostics.ProcessStartInfo
    $process.StartInfo.FileName = $HdcPath
    $process.StartInfo.Arguments = $Arguments
    $process.StartInfo.UseShellExecute = $false
    $process.StartInfo.CreateNoWindow = $true
    $process.StartInfo.RedirectStandardOutput = $true
    $process.StartInfo.RedirectStandardError = $true
    try {
        [void]$process.Start()
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(10000)) {
            $process.Kill()
            [void]$process.WaitForExit(2000)
            return [ordered]@{ status = 'timeout' }
        }
        $output = $stdout.GetAwaiter().GetResult().Trim()
        $errorText = $stderr.GetAwaiter().GetResult().Trim()
        $status = 'ok'
        if ($process.ExitCode -ne 0 -or $output -match '\[Fail\]' -or $errorText) {
            $status = 'failed'
        }
        return [ordered]@{ status = $status; exit_code = $process.ExitCode; output = $output; stderr = $errorText }
    } catch {
        return [ordered]@{ status = 'unavailable'; error_type = $_.Exception.GetType().Name }
    } finally {
        $process.Dispose()
    }
}

try {
    $addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -ne '127.0.0.1' })
    $report.addresses = @($addresses | Select-Object InterfaceAlias, IPAddress, PrefixLength)
    $report.profiles = @(Get-NetConnectionProfile | Select-Object InterfaceAlias,
        @{Name='NetworkCategory'; Expression={$_.NetworkCategory.ToString()}},
        @{Name='IPv4Connectivity'; Expression={$_.IPv4Connectivity.ToString()}})
    $report.routes = @(Get-NetRoute -AddressFamily IPv4 | Select-Object InterfaceAlias,
        DestinationPrefix, NextHop, RouteMetric)
    $listeners = @(Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -eq $Port })
    $report.listeners = @($listeners | Select-Object LocalAddress, LocalPort, OwningProcess)
    $report.processes = @($listeners.OwningProcess | Select-Object -Unique | ForEach-Object {
        Get-CimInstance Win32_Process -Filter "ProcessId=$_" | Select-Object ProcessId, ExecutablePath
    })
    $report.neighbors = @(Get-NetNeighbor -AddressFamily IPv4 | Where-Object {
        $_.State.ToString() -in @('Reachable', 'Stale', 'Incomplete', 'Unreachable')
    } | Select-Object InterfaceAlias, IPAddress, LinkLayerAddress,
        @{Name='State'; Expression={$_.State.ToString()}})
} catch {
    $report.errors += [ordered]@{ check = 'host_network'; error_type = $_.Exception.GetType().Name }
}

$report.host_health = @(foreach ($address in @('127.0.0.1') + @($report.addresses.IPAddress)) {
    $url = "http://${address}:$Port/healthz"
    try {
        $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 5
        $body = $response.Content | ConvertFrom-Json
        [ordered]@{ url = $url; http_status = [int]$response.StatusCode; status = $body.status; provider = $body.provider }
    } catch {
        [ordered]@{ url = $url; error_type = $_.Exception.GetType().Name }
    }
})

try {
    $report.firewall_profiles = @(Get-NetFirewallProfile | Select-Object Name,
        @{Name='Enabled'; Expression={$_.Enabled.ToString()}},
        @{Name='DefaultInboundAction'; Expression={$_.DefaultInboundAction.ToString()}})
    $report.firewall_candidates = @(Get-NetFirewallRule -PolicyStore ActiveStore -Enabled True -Direction Inbound |
        Where-Object { $_.DisplayName -match 'Python|emotional|robot|8000' -or $_.Action -eq 'Block' } |
        ForEach-Object {
            $rule = $_
            [ordered]@{
                name = $rule.DisplayName
                action = $rule.Action.ToString()
                profile = $rule.Profile.ToString()
                program = ($rule | Get-NetFirewallApplicationFilter).Program
                ports = ($rule | Get-NetFirewallPortFilter | Select-Object Protocol, LocalPort, RemotePort)
                addresses = ($rule | Get-NetFirewallAddressFilter | Select-Object LocalAddress, RemoteAddress)
            }
        })
} catch {
    $report.errors += [ordered]@{ check = 'firewall'; error_type = $_.Exception.GetType().Name }
}

if ($DeviceId -and (Test-Path -LiteralPath $HdcPath)) {
    $report.hdc_targets = Read-Hdc 'list targets -v'
    $targetLine = @($report.hdc_targets.output -split "`r?`n" | Where-Object { $_ -match "^$([regex]::Escape($DeviceId))\s" })
    if ($targetLine -match '\sConnected\s') {
        $report.phone_address = Read-Hdc "-t $DeviceId shell ip -4 addr show wlan0"
        $report.phone_routes = Read-Hdc "-t $DeviceId shell ip route"
        $report.phone_probes = @(foreach ($address in $report.addresses.IPAddress) {
            [ordered]@{
                destination = $address
                ping = (Read-Hdc "-t $DeviceId shell ping -c 2 -W 2 $address")
                http = (Read-Hdc "-t $DeviceId shell curl --connect-timeout 3 --max-time 5 -sS -o /dev/null -w %{http_code} http://${address}:$Port/healthz")
            }
        })
    } else {
        $report.phone_status = 'device_not_connected'
    }
} else {
    $report.phone_status = 'not_requested_or_hdc_missing'
}

$report.notes = @(
    'Host HTTP success does not prove the phone can reach this service.',
    'Firewall candidates are diagnostic evidence, not a complete effective-policy audit.',
    'An unavailable phone curl command is not a failed network test.',
    'No firewall, network, backend, USB forwarding or phone settings were changed.'
)
$report | ConvertTo-Json -Depth 8
