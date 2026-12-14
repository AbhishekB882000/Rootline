# Load_Sim: why does Windows block the Bluetooth module on this laptop?
# Read-only: changes nothing. Writes %LOCALAPPDATA%\Rootline\Logs\ble_policy_report_<PC>_<time>.txt for IT
# (never the program folder).
# Run it with ble_policy_check.bat (as administrator for the full event and policy details).
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $here '.venv\Scripts\python.exe'
$sp = Join-Path $here '.venv\Lib\site-packages'
$out = New-Object System.Collections.Generic.List[string]
function Add-Line([string]$t = '') { $out.Add($t); Write-Host $t }
function Add-Head([string]$t) { Add-Line ''; Add-Line "== $t" }

# under an enforced App Control policy PowerShell runs in Constrained Language mode: no .NET calls
$admin = 'unknown'
try { $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator) } catch {}
Add-Line "Load_Sim BLE policy check, $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), PC $env:COMPUTERNAME, administrator: $admin"
Add-Line "PowerShell language mode: $($ExecutionContext.SessionState.LanguageMode) (ConstrainedLanguage = an App Control policy is enforced)"

Add-Head 'Windows'
$cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$name = $cv.ProductName
if ([int]$cv.CurrentBuild -ge 22000) { $name = $name -replace 'Windows 10', 'Windows 11' }   # the registry still says 10
Add-Line "$name $($cv.DisplayVersion), build $($cv.CurrentBuild).$($cv.UBR), edition $($cv.EditionID)"
$joined = (Get-CimInstance Win32_ComputerSystem).PartOfDomain
Add-Line "Domain joined: $joined"
try { $mdm = Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Enrollments' -ErrorAction Stop | Where-Object { (Get-ItemProperty $_.PSPath).ProviderID } ; Add-Line "MDM (Intune) enrolled: $([bool]$mdm)" } catch { Add-Line 'MDM (Intune) enrolled: unknown' }

Add-Head 'Python environment (.venv)'
if (Test-Path $py) {
    & $py -c "import sys,struct;print(sys.version.split()[0], str(struct.calcsize('P')*8)+'-bit', sys.base_prefix)" 2>&1 | ForEach-Object { Add-Line "$_" }
    & $py -m pip list 2>$null | Select-String -Pattern '^(bleak|winrt)' | ForEach-Object { Add-Line "  $($_.Line)" }
    Add-Line 'Import test (what the BLE scan does first):'
    & $py -c "import winrt.windows.devices.bluetooth; print('  OK: winrt imports')" 2>&1 | Select-Object -Last 1 | ForEach-Object { Add-Line "  $_" }
} else { Add-Line "No .venv at ${py}: start Load_Sim.bat once first." }

Add-Head 'Native files in the .venv (a policy that blocks _winrt may block these too)'
$natives = @()
if (Test-Path $sp) { $natives = Get-ChildItem $sp -Recurse -Include *.pyd, *.dll -ErrorAction SilentlyContinue }
foreach ($f in $natives) {
    $sig = Get-AuthenticodeSignature $f.FullName
    $motw = [bool](Get-Item $f.FullName -Stream Zone.Identifier -ErrorAction SilentlyContinue)
    $line = '  {0,-10} MOTW={1,-5} {2}' -f $sig.Status, $motw, $f.FullName.Substring($sp.Length + 1)
    if ($f.Name -like '_winrt*') {
        $h = (Get-FileHash $f.FullName -Algorithm SHA256).Hash
        $line += "`n             SHA256 $h, $($f.Length) bytes"
    }
    Add-Line $line
}

Add-Head 'Smart App Control'
$sac = $null
try { $sac = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy' -ErrorAction Stop).VerifiedAndReputablePolicyState } catch {}
$sacText = @{ 0 = 'Off'; 1 = 'On (enforcing)'; 2 = 'Evaluation' }[[int]$sac]
Add-Line "VerifiedAndReputablePolicyState = $sac ($(if ($null -eq $sac) { 'not present' } else { $sacText }))"

Add-Head 'App Control (WDAC) status'
try {
    $dg = Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard -ErrorAction Stop
    $m = @{ 0 = 'Off'; 1 = 'Audit'; 2 = 'Enforced' }
    Add-Line "Kernel-mode code integrity policy: $($m[[int]$dg.CodeIntegrityPolicyEnforcementStatus])"
    Add-Line "User-mode code integrity policy (blocks DLLs in user programs): $($m[[int]$dg.UsermodeCodeIntegrityPolicyEnforcementStatus])"
} catch { Add-Line "DeviceGuard status not available: $($_.Exception.Message)" }
$citool = Join-Path $env:SystemRoot 'System32\CiTool.exe'
if (Test-Path $citool) {
    try {
        $j = & $citool --list-policies --json 2>$null | Out-String | ConvertFrom-Json
        foreach ($p in $j.Policies) {
            if ($p.IsEnforced) { Add-Line ('  enforced policy: {0}  id {1}  system={2}  signed={3}' -f $p.FriendlyName, $p.PolicyID, $p.IsSystemPolicy, $p.IsSignedPolicy) }
        }
    } catch { Add-Line "  CiTool could not list policies (run as administrator): $($_.Exception.Message)" }
}

Add-Head 'Code Integrity blocks of Python files (last 30 days)'
$found = 0
try {
    $ev = Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-CodeIntegrity/Operational'; Id = 3033, 3034, 3076, 3077, 3089; StartTime = (Get-Date).AddDays(-30) } -ErrorAction Stop
    foreach ($e in $ev) {
        if ($e.Message -notmatch '\.pyd|python|_winrt|site-packages') { continue }
        $found++
        if ($found -gt 12) { continue }
        $x = [xml]$e.ToXml()
        $d = @{}; foreach ($n in $x.Event.EventData.Data) { $d[$n.Name] = $n.'#text' }
        $mode = @{ 3033 = 'BLOCKED (signing level)'; 3034 = 'audit only'; 3076 = 'audit only'; 3077 = 'BLOCKED (policy)'; 3089 = 'signature details' }[$e.Id]
        Add-Line "  $($e.TimeCreated)  event $($e.Id) $mode"
        Add-Line "    file:    $($d['File Name'])"
        Add-Line "    process: $($d['Process Name'])"
        if ($d['PolicyName'] -or $d['PolicyID']) { Add-Line "    policy:  $($d['PolicyName']) $($d['PolicyID']) $($d['PolicyGUID'])" }
    }
} catch { Add-Line "  could not read the Code Integrity log (run as administrator): $($_.Exception.Message)" }
Add-Line "  matching events: $found"

Add-Head 'AppLocker'
try {
    $al = Get-AppLockerPolicy -Effective -ErrorAction Stop
    $dll = $al.RuleCollections | Where-Object { $_.RuleCollectionType -eq 'Dll' }
    Add-Line "DLL rules in effect: $(if ($dll -and $dll.Count -gt 0) { 'yes (' + $dll.EnforcementMode + ')' } else { 'no' })"
} catch { Add-Line "AppLocker policy not readable: $($_.Exception.Message)" }

Add-Head 'Conclusion'
$userWdac = $dg -and [int]$dg.UsermodeCodeIntegrityPolicyEnforcementStatus -eq 2
if ([int]$sac -eq 1) {
    Add-Line 'Smart App Control is ON. It blocks unsigned files that Microsoft has no good reputation for, such as'
    Add-Line "bleak's winrt\_winrt.cp312-win_amd64.pyd. Smart App Control has no per-file allow list."
    Add-Line 'See README, BLE blocked by Windows, case A.'
} elseif ($userWdac) {
    Add-Line 'An App Control (WDAC) policy is enforced for user programs. It refuses the unsigned _winrt .pyd.'
    Add-Line 'IT can allow these files with a supplemental policy (hash rules for the files above).'
    Add-Line 'See README, BLE blocked by Windows, case B.'
} elseif ($dll -and $dll.Count -gt 0) {
    Add-Line 'AppLocker DLL rules are in effect. IT can add a rule for the .venv folder or the file hashes above.'
    Add-Line 'See README, BLE blocked by Windows, case C.'
} else {
    Add-Line 'No blocking policy found right now. If the BLE scan still fails, run this again as administrator'
    Add-Line 'just after the failure and send the report.'
}

$logs = Join-Path $env:LOCALAPPDATA 'Rootline\Logs'
New-Item -ItemType Directory -Force $logs | Out-Null
$file = Join-Path $logs ("ble_policy_report_{0}_{1}.txt" -f $env:COMPUTERNAME, (Get-Date -Format 'yyyyMMdd_HHmmss'))
$out | Out-File -FilePath $file -Encoding utf8
Write-Host ''
Write-Host "Report saved: $file"
