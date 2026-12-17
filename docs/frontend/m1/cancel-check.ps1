# Continue after the real r1/r2 round trip on a fresh backend with FP_E01_TRACE=1.
$trace = Join-Path $Runtime 'requests.jsonl'
if (!(Test-Path -LiteralPath $trace)) { throw 'Set FP_E01_TRACE=1 before starting Vite' }
$cancelScript = Get-Content -LiteralPath "$PSScriptRoot/cancel-check.js" -Raw -Encoding utf8
function Invoke-E01Cancel([string]$Mode) {
    $result = Read-E01Result ($cancelScript.Replace('TEST_MODE',$Mode))
    if ($result.mode -ne $Mode) { throw "Missing cancellation evidence: $Mode" }
    [IO.File]::WriteAllText("$Output/$Mode.json",($result | ConvertTo-Json -Depth 12))
    return $result
}
function Save-E01Retry([string]$Folder,[string]$Expected) {
    $Output = Join-Path $Output $Folder
    New-Item -ItemType Directory -Path $Output | Out-Null
    Wait-E01State "document.querySelector('a[download]')?.dataset.job==='$Expected' && document.querySelector('button.primary:enabled')"
    Save-E01Playback 'r2'
    $artifact = Read-E01Result "JSON.parse(document.querySelector('pre').textContent).artifacts.at(-1)"
    if($artifact.jobId -ne $Expected){throw 'Played the wrong retry'}
    [IO.File]::WriteAllText("$Output/artifact.json",($artifact | ConvertTo-Json))
}
function Save-E01Trace([int]$Offset,[string]$Name) {
    $rows = @(Get-Content -LiteralPath $trace | Select-Object -Skip $Offset | ForEach-Object { $_ | ConvertFrom-Json })
    [IO.File]::WriteAllText("$Output/$Name.json",(ConvertTo-Json -InputObject $rows -Depth 6))
}
$lost = Invoke-E01Cancel 'lost'
$offset = @(Get-Content -LiteralPath $trace).Count
Invoke-E01Browser 'reload' @() | Out-Null
Wait-E01State "document.querySelector('.export-job')?.dataset.state==='cancelled' && document.querySelector('button.primary:enabled') && document.querySelector('video')?.readyState>=2"
$restored = Invoke-E01Cancel 'restored'
Save-E01Trace $offset 'cancel-refresh'
$lostPost = Invoke-E01Cancel 'drop202'
$offset = @(Get-Content -LiteralPath $trace).Count
Invoke-E01Browser 'reload' @() | Out-Null
Save-E01Retry 'retry' $lostPost.submitted.jobId
Save-E01Trace $offset 'retry-refresh'
$late = Invoke-E01Cancel 'late'
$winner = Invoke-E01Cancel 'winner'
Save-E01Retry 'winner' $winner.submitted.jobId
$counter = Join-Path $PSScriptRoot '../../../../backend/experiments/backend-import/counts.ps1'
$csv = & powershell.exe -NoProfile -File $counter -Runtime $Runtime
if ($LASTEXITCODE) { throw 'Failed to read registrations' }
$stats = @($csv | ConvertFrom-Csv)
[IO.File]::WriteAllLines("$Output/counts.csv",[string[]]$csv)
[IO.File]::WriteAllText("$Output/counts.json",(ConvertTo-Json -InputObject $stats))
Copy-Item -LiteralPath $trace -Destination $Output
& node "$PSScriptRoot/compare-cancel.mjs" $Output
if($LASTEXITCODE){throw 'Unexpected cancellation result'}
Write-Output "Cancel PASS. Evidence $Output"
