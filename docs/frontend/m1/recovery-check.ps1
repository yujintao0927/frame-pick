# Shared helpers and the fresh E01 tab are provided by smoke.ps1 -Recovery.
$trace = Join-Path $Runtime 'requests.jsonl'
if (!(Test-Path -LiteralPath (Join-Path $Runtime 'container-id'))) { throw 'Backend counts support required' }

function Start-E01Interruption([string]$Point) {
    $scriptText = @'
(()=>{
  const original=window.fetch.bind(window)
  window.fetch=async(url,init)=>{
    const result=await original(url,init)
    const request=new URL(url,location.href)
    const point='INTERRUPTION'
    const hit=point==='edit' ? request.pathname.endsWith('/edits') :
      point==='post' ? request.pathname.endsWith('/jobs') : request.pathname.includes('/jobs/export-')
    if(!hit)return result
    window.fetch=original
    window.lost={point,method:init.method||'GET',key:init.headers?.['Idempotency-Key'],
      body:init.body&&JSON.parse(init.body),path:request.pathname,status:result.status,
      response:await result.clone().json()}
    if(point==='edit')throw new TypeError('test: edit response lost after commit')
    return new Promise(()=>{})
  }
  return true
})()
'@
    Read-E01Result ($scriptText.Replace('INTERRUPTION',$Point)) | Out-Null
}
function Save-E01Interruption([string]$Point) {
    Wait-E01State 'window.lost?.response'
    $lost = Read-E01Result 'window.lost'
    if ($lost.point -ne $Point -or $lost.status -notin @(200,202)) { throw 'Invalid interruption' }
    [IO.File]::WriteAllText("$Output/$Point.json",($lost | ConvertTo-Json -Depth 10))
    return $lost
}
function Resume-E01Export([string]$Point,[string]$Version) {
    $lost = Save-E01Interruption $Point
    $offset = @(Get-Content -LiteralPath $trace).Count
    Invoke-E01Browser 'reload' @() | Out-Null
    Save-E01Playback $Version
    $result = Read-E01Result "JSON.parse(document.querySelector('pre').textContent).artifacts.at(-1)"
    $requests = @(Get-Content -LiteralPath $trace | Select-Object -Skip $offset | ForEach-Object { $_ | ConvertFrom-Json })
    $posts = @($requests | Where-Object method -eq 'POST')
    $polls = @($requests | Where-Object path -eq ('/jobs/'+$lost.response.jobId))
    if (!$polls.Count -or $result.jobId -ne $lost.response.jobId -or $result.revision -ne $Version) { throw 'Wrong job resumed' }
    if ($Point -eq 'get' -and $posts.Count) { throw 'Unexpected POST after receiving job ID' }
    if ($Point -eq 'post' -and ($posts.Count -ne 1 -or $posts[0].key -ne $lost.key)) { throw 'Wrong POST replay' }
    [IO.File]::WriteAllText("$Output/$Point-resumed.json",(@{requests=$requests;artifact=$result} | ConvertTo-Json -Depth 8))
}
Start-E01Interruption 'get'
Select-E01Control 'button.primary'
Resume-E01Export 'get' 'r1'
$firstPage = $page
$intentKey = (Read-E01Result "({key:Object.keys(sessionStorage).find(k=>k.startsWith('frame-pick:synthetic-E01:'))})").key
if(!$intentKey -or $intentKey -notmatch '^frame-pick:synthetic-E01:[a-zA-Z0-9:_-]+$'){throw 'Missing scoped intent key'}
$offset = @(Get-Content -LiteralPath $trace).Count
$page = (& $cli tab create --worktree current --url $url --json | ConvertFrom-Json).result.browserPageId
if(!$page){throw 'No second tab'}
& $cli snapshot --page $page --interactive | Out-Null
Wait-E01State "document.querySelector('main > .tools strong')?.innerText.startsWith('r1')"
if (@(Get-Content -LiteralPath $trace).Count -ne $offset) { throw 'Tab without intent started a task' }
Read-E01Result "(sessionStorage.setItem('$intentKey','{'),true)" | Out-Null
Invoke-E01Browser 'reload' @() | Out-Null
Wait-E01State "document.querySelector('main > .tools strong')?.innerText.startsWith('r1') && document.querySelector('button.primary:enabled')"
if (@(Get-Content -LiteralPath $trace).Count -ne $offset) { throw 'Corrupt cache started a task' }
$otherPage = $page
$page = $firstPage
Start-E01Interruption 'edit'
Select-E01Control 'main > .tools button:first-of-type'
$edit = Save-E01Interruption 'edit'
Wait-E01State "document.querySelector('main > .tools strong')?.innerText.startsWith('r2')"
if($edit.response.revision -ne 'r2'){throw 'Edit was not committed'}
if (Read-E01Result "Boolean(JSON.parse(document.querySelector('pre').textContent).receipt)") { throw 'Missing edit receipt treated as success' }
$page = $otherPage
Select-E01Control 'main > .tools button:first-of-type'
Wait-E01State "document.querySelector('main > .tools strong')?.innerText.startsWith('r2')"
Select-E01Control 'main > .tools button:last-of-type'
Wait-E01State "JSON.parse(document.querySelector('pre').textContent).stale?.current==='r2'"
$stale = Read-E01Result "JSON.parse(document.querySelector('pre').textContent).stale"
if($stale.accepted){throw 'Old revision accepted'}
[IO.File]::WriteAllText("$Output/stale.json",($stale | ConvertTo-Json))
$page = $firstPage
Start-E01Interruption 'post'
Select-E01Control 'button.primary'
Resume-E01Export 'post' 'r2'
$all = @(Get-Content -LiteralPath $trace | ForEach-Object { $_ | ConvertFrom-Json })
if (@($all | Where-Object path -eq '/edits').Count -ne 1) { throw 'Edit repeated' }
Copy-Item -LiteralPath $trace -Destination $Output
$counter = Join-Path $PSScriptRoot '../../../../backend/experiments/backend-import/counts.ps1'
$csv = & powershell.exe -NoProfile -File $counter -Runtime $Runtime
$stats = @($csv | ConvertFrom-Csv)
if ($LASTEXITCODE -or $stats.Count -ne 2) { throw 'Expected exactly two export jobs' }
foreach ($version in 'r1','r2') {
    $job = @($stats | Where-Object revision -eq $version)
    $point = if ($version -eq 'r1') {'get'} else {'post'}
    $receipt = Get-Content -Raw -LiteralPath "$Output/$point-resumed.json" | ConvertFrom-Json
    if ($job.Count -ne 1 -or $job[0].job_id -ne $receipt.artifact.jobId -or
        $job[0].registered -ne '1' -or $job[0].receipts -ne '1' -or $job[0].hashes -ne '1') {
        throw 'Wrong export registration count or job'
    }
}
[IO.File]::WriteAllLines("$Output/counts.csv",[string[]]$csv)
Write-Output "Recovery PASS. Evidence directory $Output. Tabs $firstPage $otherPage"
