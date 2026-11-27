param([string]$RetryAnalysisJob, [string]$ExpectedVideo)
$ErrorActionPreference = 'Stop'
if ($RetryAnalysisJob -and ($RetryAnalysisJob -notmatch '^[a-f0-9]{32}$' -or $ExpectedVideo -notmatch '^[A-Za-z0-9_-]{11}$')) { throw 'Invalid analysis recovery identifiers.' }
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$taskPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
# Match only this checkout's service processes, then collect their descendants.
$allProcesses = @(Get-CimInstance Win32_Process)
$services = @($allProcesses | Where-Object {
    $_.CommandLine -and $_.CommandLine.Contains($taskPython) -and $_.CommandLine -match '-m service\.local (run|api|worker)'
})
$serviceList = [System.Collections.Generic.List[object]]::new()
foreach ($service in $services) { $serviceList.Add($service) }
# Older launchers omitted the optional "run" argument and used a relative
# interpreter path. Identify those supervisors through their verified children.
for ($index = 0; $index -lt $serviceList.Count; $index++) {
    $parent = $allProcesses | Where-Object ProcessId -eq $serviceList[$index].ParentProcessId | Select-Object -First 1
    if ($parent -and $parent.CommandLine -match '-m service\.local(?:\s|$)' -and -not @($serviceList | Where-Object ProcessId -eq $parent.ProcessId).Count) { $serviceList.Add($parent) }
}
$services = @($serviceList.ToArray())
$taskIds = [System.Collections.Generic.List[int]]::new()
foreach ($service in $services) { if (-not $taskIds.Contains([int]$service.ProcessId)) { $taskIds.Add([int]$service.ProcessId) } }
for ($index = 0; $index -lt $taskIds.Count; $index++) {
    foreach ($child in $allProcesses) {
        if ($child.ParentProcessId -eq $taskIds[$index] -and -not $taskIds.Contains([int]$child.ProcessId)) { $taskIds.Add([int]$child.ProcessId) }
    }
}
Write-Host 'Restarting this Shortlist checkout with the download and analysis fixes...'
foreach ($service in $services | Where-Object CommandLine -Match 'service\.local(?:\s+run(?:\s|$)|\s*$)') { Stop-Process -Id $service.ProcessId -Force -ErrorAction SilentlyContinue }
for ($index = $taskIds.Count - 1; $index -ge 0; $index--) { Stop-Process -Id $taskIds[$index] -Force -ErrorAction SilentlyContinue }
Set-Location -LiteralPath $projectRoot
if ($RetryAnalysisJob) {
    & $taskPython (Join-Path $PSScriptRoot 'retry-analysis.py') $RetryAnalysisJob $ExpectedVideo
    if ($LASTEXITCODE -ne 0) { Write-Warning 'The analysis could not be recovered; continuing to start the services.' }
}
& (Join-Path $projectRoot 'start-local-web.bat')
