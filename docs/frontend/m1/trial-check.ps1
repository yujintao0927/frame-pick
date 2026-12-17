# Run after history reaches r4. Only the test harness reads head before and after.
$files = @('base.mp4','r2.json','r3.json','r4.json' | ForEach-Object { (Resolve-Path (Join-Path $env:FP_TRIAL_INPUT $_)).Path })
$files += (Resolve-Path (Join-Path $env:FP_TRIAL_OUTPUT 'report.json')).Path
$files += (Get-ChildItem $env:FP_TRIAL_OUTPUT -Filter 'trial-*-export.mp4' -File).FullName
if ($files.Count -ne 8) { throw 'Expected three media outputs' }
$endpoint = "http://127.0.0.1:$Port/api/v1/projects/synthetic-E01"
$before = (Invoke-WebRequest -UseBasicParsing $endpoint).Content
if (($before | ConvertFrom-Json).revision -ne 'r4') { throw 'Expected r4' }
$offset = @(Get-Content $trace).Count
Select-E01Control '.trial summary'
if ($env:FP_TRIAL_DIR) {
    $samples = @((Join-Path $env:FP_TRIAL_CONTRACTS 'caption-trial.json'))
    $samples += (Get-ChildItem $env:FP_TRIAL_DIR -Filter 'trial-r?-export.mp4' -File).FullName
    Invoke-E01Browser 'upload' @('--selector','.trial input','--files',($samples -join ',')) | Out-Null
    Wait-E01State "document.querySelector('.trial [data-source]')?.dataset.source==='fixture' && document.querySelector('[data-trial-job]')?.dataset.trialJob==='trial-r4' && document.querySelector('.trial video')?.readyState>=2"
}
Read-E01Result "(()=>{document.querySelector('.trial input').addEventListener('change',e=>window.trialFiles=Array.from(e.target.files),{once:true}); return true})()" | Out-Null
Invoke-E01Browser 'upload' @('--selector','.trial input','--files',($files -join ',')) | Out-Null
Wait-E01State "document.querySelector('.trial [data-source]')?.dataset.source==='report' && document.querySelector('.trial video')?.readyState>=2"
$result = Read-E01Result (Get-Content "$PSScriptRoot/trial-check.js" -Raw -Encoding utf8)
if ($result.rows.Count -ne 3 -or !$result.rejected -or !$result.late) { throw 'Incomplete trial check' }
$after = (Invoke-WebRequest -UseBasicParsing $endpoint).Content
if ($before -cne $after -or @(Get-Content $trace).Count -ne $offset) { throw 'Head or export activity changed' }
$counts = & powershell.exe -NoProfile -File $counter -Runtime $Runtime
if ($LASTEXITCODE -or (Compare-Object (Get-Content "$Output/counts.csv") $counts)) { throw 'Export ledger changed' }
[IO.File]::WriteAllText("$Output/trial.json",(@{preview=$result;head=$before|ConvertFrom-Json;ledgerUnchanged=$true} | ConvertTo-Json -Depth 12))
Write-Output "Trial PASS. Evidence $Output/trial.json"
