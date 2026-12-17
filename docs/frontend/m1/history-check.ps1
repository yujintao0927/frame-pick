# Continue on the real r2 player. -Recovery also exercises two independent editors.
$trace = Join-Path $Runtime 'requests.jsonl'
if (!(Test-Path -LiteralPath $trace)) { throw 'Set FP_E01_TRACE=1 before starting Vite' }
$historyLog = [ordered]@{}
function Set-E01Caption([bool]$Hold) {
    Wait-E01State "document.querySelector('.correct-caption:enabled') && document.querySelector('video')?.readyState >= 2"
    Select-E01Control '.correct-caption'
    Wait-E01State "document.querySelector('.save-caption:enabled') && document.querySelector('.cue')?.dataset.cue==='pdf'"
    $scriptText = @'
(()=>{
  const original=window.fetch.bind(window)
  window.fetch=async(url,init)=>{
    const response=await original(url,init)
    if(!new URL(url,location.href).pathname.endsWith('/edits'))return response
    window.fetch=original
    window.submission={key:init.headers['Idempotency-Key'],body:JSON.parse(init.body),
      status:response.status,receipt:await response.clone().json()}
    if(HOLD)await new Promise(resolve=>{window.release=resolve})
    return response
  }
  return true
})()
'@
    Read-E01Result ($scriptText.Replace('HOLD',$Hold.ToString().ToLowerInvariant())) | Out-Null
}
function Read-E01Caption([string]$Revision) {
    Wait-E01State "document.querySelector('.snapshot')?.dataset.revision==='$Revision' && document.querySelector('input[type=file]:enabled')"
    $result = Read-E01Result @'
(()=>{
  const q=s=>document.querySelector(s)
  if(q('video,a[download],button.primary,.cue,.subtitle,.save-caption'))throw Error('Snapshot exposed stale media')
  const snapshot=JSON.parse(q('pre').textContent).snapshot
  if(q('.saved-text').textContent!==snapshot.caption.displayText)throw Error('Snapshot text mismatch')
  if(Boolean(q('.undo-caption'))!==(snapshot.revision==='r3'))throw Error('Wrong undo state')
  return {snapshot,note:q('[role=status]').textContent}
})()
'@
    return $result
}
$primaryPage = $page
Set-E01Caption $Recovery.IsPresent
if($Recovery){
    $page = $otherPage
    Select-E01Control 'button.primary'
    Set-E01Caption $false
    $page = $primaryPage
}
$offset = @(Get-Content -LiteralPath $trace).Count
Select-E01Control '.save-caption'
Wait-E01State 'window.submission?.status===200'
$historyLog.save = Read-E01Result 'window.submission'
if ($Recovery) {
    if(Read-E01Result "Boolean(document.querySelector('aside > .tools button:enabled,aside input:enabled,.save-caption:enabled'))"){throw 'Local edits allowed while awaiting save'}
    $page = $otherPage
    Select-E01Control '.save-caption'
    Wait-E01State 'window.submission?.status===409'
    $historyLog.conflict = Read-E01Result 'window.submission'
    Wait-E01State "JSON.parse(document.querySelector('pre').textContent).conflict?.currentRevision==='r3'"
}
$historyLog.saved = Read-E01Caption 'r3'
Invoke-E01Browser 'reload' @() | Out-Null
$historyLog.restored = Read-E01Caption 'r3'
Select-E01Control '.undo-caption'
$historyLog.undo = Read-E01Caption 'r4'
$historyLog.undoWrite = Read-E01Result "JSON.parse(document.querySelector('pre').textContent).captionWrite"
Invoke-E01Browser 'reload' @() | Out-Null
$historyLog.afterReload = Read-E01Caption 'r4'
foreach($old in 'r2','r3'){
    Select-E01Control "[data-history=$old]"
    Wait-E01State "document.querySelector('.past')?.dataset.revision==='$old'"
    $historyLog[$old] = Read-E01Result "({text:document.querySelector('.past p').textContent,current:document.querySelector('.snapshot').dataset.revision,saved:document.querySelector('.saved-text').textContent})"
}
if ($Recovery) {
    $page = $primaryPage
    Read-E01Result '(window.release(),true)' | Out-Null
    $historyLog.late = Read-E01Caption 'r4'
    $historyLog.lateWrite = Read-E01Result "JSON.parse(document.querySelector('pre').textContent).captionWrite"
}
$historyLog.requests = @(Get-Content -LiteralPath $trace | Select-Object -Skip $offset | ForEach-Object { $_ | ConvertFrom-Json })
$path = Join-Path $Output 'caption-history-evidence.json'
[IO.File]::WriteAllText($path,($historyLog | ConvertTo-Json -Depth 15))
& node "$PSScriptRoot/compare-history.mjs" $path
if($LASTEXITCODE){throw 'Unexpected caption history'}
Write-Output "History PASS. Evidence $path"
