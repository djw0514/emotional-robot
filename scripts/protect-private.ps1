# Remove broad local-user access while preserving service and managed tool identities.
[CmdletBinding()]
param([switch]$Apply)

$ErrorActionPreference = 'Stop'
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$serviceSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
$broadSids = @('S-1-5-11', 'S-1-5-32-545') # Authenticated Users and builtin Users.
$report = @()
foreach ($relative in @('data\private', 'data\secrets', '.env')) {
    $target = [System.IO.Path]::GetFullPath((Join-Path $projectRoot $relative))
    if (-not $target.StartsWith($projectRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Refusing an ACL change outside the workspace.'
    }
    if (-not (Test-Path -LiteralPath $target)) { continue }
    $item = Get-Item -LiteralPath $target -Force
    if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw 'Refusing an ACL change through a reparse point.'
    }
    $acl = Get-Acl -LiteralPath $target
    if ($Apply) {
        # icacls preserves inherited generic access masks that .NET's public
        # FileSystemAccessRule constructor cannot round-trip on Windows.
        $aclTool = Join-Path $env:SystemRoot 'System32\icacls.exe'
        $null = & $aclTool $target '/inheritance:d'
        if ($LASTEXITCODE -ne 0) { throw 'Could not protect ACL inheritance.' }
        $null = & $aclTool $target '/remove:g' '*S-1-5-11' '*S-1-5-32-545'
        if ($LASTEXITCODE -ne 0) { throw 'Could not remove broad user grants.' }
        $permission = if ($item.PSIsContainer) { ':(OI)(CI)(F)' } else { ':(F)' }
        $ownGrant = '*' + $serviceSid.Value + $permission
        $null = & $aclTool $target '/grant:r' $ownGrant
        if ($LASTEXITCODE -ne 0) { throw 'Could not grant the service identity access.' }
        $acl = Get-Acl -LiteralPath $target
    }
    $broadRules = @($acl.Access | Where-Object {
        $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value -in $broadSids
    })
    $report += [ordered]@{ path = $relative; applied = [bool]$Apply;
        inheritance_disabled = $acl.AreAccessRulesProtected; broad_user_rules = $broadRules.Count }
}
$report | ConvertTo-Json
if (@($report | Where-Object { $_.broad_user_rules -gt 0 }).Count) { exit 1 }
