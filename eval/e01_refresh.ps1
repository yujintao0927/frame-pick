# Run in evaluation against an isolated E01 Vite instance already at r2.
param(
    [Parameter(Mandatory)][int]$Port,
    [Parameter(Mandatory)][ValidateSet('none','known','lost')][string]$Mode,
    [Parameter(Mandatory)][string]$Receipts
)
$ErrorActionPreference = 'Stop'
$cli = if ($env:ORCA_CLI_COMMAND) { $env:ORCA_CLI_COMMAND } else { 'orca' }
$url = "http://127.0.0.1:$Port/e01.html"
$before = @(Get-ChildItem -LiteralPath $Receipts -File -Filter 'export-*.json' | Select-Object -ExpandProperty Name)
$trace = Join-Path (Split-Path -Parent $Receipts) 'requests.jsonl'
$offset = @(Get-Content -LiteralPath $trace).Count
$page = (& $cli tab create --worktree current --url $url --json | ConvertFrom-Json).result.browserPageId
if (!$page) { throw 'No isolated tab' }

function Invoke-RefreshAction([string]$Action, [string[]]$Options) {
    $reply = & $cli $Action --page $page --expect-url $url @Options
    if ($LASTEXITCODE) { throw "Orca $Action failed" }
    return ($reply -join [Environment]::NewLine)
}
function Read-RefreshState([string]$Expression) {
    Invoke-RefreshAction 'eval' @('--expression', $Expression) | ConvertFrom-Json
}
function Wait-RefreshState([string]$Expression) {
    $until = (Get-Date).AddSeconds(30)
    do {
        if (Read-RefreshState "({ok:Boolean($Expression)})" | Where-Object ok) { return }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $until)
    throw "Timeout: $Expression"
}

# Hold only the page's consumption of a real response. Reload discards this hook.
$hold = @'
(mode => {
  const real = window.fetch
  const state = window.__qc = {mode}
  window.fetch = async (...args) => {
    const path = String(args[0])
    const reply = await real(...args)
    if (path.endsWith('/jobs') && args[1]?.method === 'POST' && reply.status === 202) {
      state.job = (await reply.clone().json()).jobId
      state.key = new Headers(args[1].headers).get('Idempotency-Key')
      if (mode === 'lost') {
        state.paused = true
        return new Promise(() => {})
      }
    }
    if (mode === 'known' && state.job && path.endsWith('/jobs/' + state.job)) {
      state.paused = true
      return new Promise(() => {})
    }
    return reply
  }
  return true
})
'@
$observe = @'
(() => {
  const requests = performance.getEntriesByType('resource').map(e => new URL(e.name).pathname)
    .filter(p => p.endsWith('/jobs') || p.includes('/jobs/export-'))
    .map(p => p.split('/synthetic-E01/').pop())
  const record = JSON.parse(document.querySelector('pre').textContent)
  return {requests,artifacts:record.artifacts,duration:document.querySelector('video')?.duration,
    revision:document.querySelector('.tools strong')?.textContent.slice(0,2)}
})()
'@
try {
    & $cli snapshot --page $page --interactive | Out-Null
    $ready = "document.querySelector('.tools strong')?.textContent.startsWith('r2') && document.querySelector('button.primary:enabled')"
    Wait-RefreshState $ready
    $initial = Read-RefreshState $observe
    if ($initial.requests.Count) { throw 'Unexpected automatic export without intent' }
    if ($Mode -eq 'none') {
        # No click or fetch hook. Observe both sides of a real same-tab reload.
        Invoke-RefreshAction 'reload' @() | Out-Null
        Wait-RefreshState $ready
        Start-Sleep -Seconds 2
        $after = Read-RefreshState $observe
        foreach ($state in $initial, $after) {
            if ($state.revision -cne 'r2' -or $state.requests.Count -or
                $state.artifacts.Count -or $null -ne $state.duration) {
                throw 'Unexpected export or playback without intent'
            }
        }
        $lines = @(Get-Content -LiteralPath $trace)
        $files = @(Get-ChildItem -LiteralPath $Receipts -File -Filter 'export-*.json' |
            Select-Object -ExpandProperty Name)
        if ($lines.Count -ne $offset -or $files.Count -ne $before.Count -or
            @($files | Where-Object { $_ -notin $before }).Count) {
            throw 'Server activity or receipt change without intent'
        }
        [ordered]@{mode=$Mode;before=$initial;after=$after;serverRequests=($lines.Count - $offset);
                   newReceipts=($files.Count - $before.Count)} |
            ConvertTo-Json -Depth 6
        return
    }
    Read-RefreshState "($hold)('$Mode')" | Out-Null
    Invoke-RefreshAction 'click' @('--selector','button.primary') | Out-Null
    Wait-RefreshState 'window.__qc?.paused'
    $held = Read-RefreshState 'window.__qc'
    if ($held.job -cnotmatch '^export-[a-zA-Z0-9_-]+$' -or $held.key -cne 'export-r2') { throw 'Unexpected export' }
    Invoke-RefreshAction 'reload' @() | Out-Null
    Wait-RefreshState "document.querySelector('.tools strong')?.textContent.startsWith('r2')"
    try { Wait-RefreshState "document.querySelector('video')?.readyState>=2" }
    finally {
        $result = Read-RefreshState $observe
        [ordered]@{held=$held;after=$result} | ConvertTo-Json -Depth 6
    }
    $poll = 'jobs/' + $held.job
    $posts = @($result.requests | Where-Object { $_ -ceq 'jobs' })
    $gets = @($result.requests | Where-Object { $_ -ceq $poll })
    if ($posts.Count -ne [int]($Mode -eq 'lost') -or !$gets.Count -or
        $result.requests.Count -ne ($posts.Count + $gets.Count) -or
        ($Mode -eq 'lost' -and $result.requests[0] -cne 'jobs')) { throw 'Unexpected recovery requests' }
    $item = $result.artifacts[0]
    if ($result.revision -cne 'r2' -or $result.duration -ne 11 -or $result.artifacts.Count -ne 1 -or
        $item.revision -cne 'r2' -or $item.jobId -cne $held.job -or $item.artifactId -cne $held.job) {
        throw 'Wrong restored artifact'
    }
    $name = $held.job + '.json'
    $receipt = Get-Content -LiteralPath (Join-Path $Receipts $name) -Raw -Encoding utf8 | ConvertFrom-Json
    $extra = @(Get-ChildItem -LiteralPath $Receipts -File -Filter 'export-*.json' |
        Where-Object { $_.Name -notin $before -and $_.Name -cne $name })
    if ($extra.Count -or $receipt.jobId -cne $held.job -or $receipt.revision -cne 'r2' -or
        !$receipt.sha256 -or $receipt.sha256 -cne $item.sha256) { throw 'Unmatched registration' }
    $requests = @(Get-Content -LiteralPath $trace | Select-Object -Skip $offset | ForEach-Object { $_ | ConvertFrom-Json })
    $submitted = @($requests | Where-Object { $_.path -ceq '/jobs' })
    if ($submitted.Count -ne (1 + $posts.Count)) { throw 'Unexpected server submission count' }
    foreach ($request in $submitted) {
        if ($request.method -cne 'POST' -or $request.status -ne 202 -or $request.key -cne $held.key) {
            throw 'Replay key or response changed'
        }
    }
    foreach ($request in $requests) {
        if ($request.path -clike '/jobs/*' -and $request.path -cne "/$poll") { throw 'Different job' }
        if ($request.path -clike '/artifacts/*' -and
            ($request.path -cne ('/artifacts/' + $held.job) -or $request.revision -cne 'r2')) {
            throw 'Stale download'
        }
    }
}
finally {
    & $cli tab close --page $page --json | Out-Null
}
