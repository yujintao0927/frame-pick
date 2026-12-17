# Run against a fresh local backend and a running Vite dev server.
param(
    [Parameter(Mandatory)][string]$Runtime,
    [Parameter(Mandatory)][string]$Output,
    [int]$Port = 18764,
    [switch]$Recovery,
    [switch]$History,
    [switch]$Cancel,
    [switch]$Trial
)
$ErrorActionPreference = 'Stop'
if ($Trial -and !$History) { throw 'Trial requires -History' }
if ($Recovery -and $Cancel) { throw 'Use separate fresh instances for cancellation and recovery' }
$cli = if ($env:ORCA_CLI_COMMAND) { $env:ORCA_CLI_COMMAND } else { 'orca' }
$url = "http://127.0.0.1:$Port/e01.html"
$dir = Join-Path (Resolve-Path -LiteralPath $Runtime).Path 'sources'
$files = Get-ChildItem -LiteralPath $dir -File | Where-Object Name -Match '^[a-j]\.mov$' | Sort-Object Name -Descending
if ($files.Count -ne 10 -or !(Test-Path -LiteralPath (Join-Path $dir 'manifest.json'))) { throw 'E01 sources required' }
if (Test-Path -LiteralPath $Output) { throw 'Use a new output directory' }
New-Item -ItemType Directory -Path $Output | Out-Null
$created = & $cli tab create --worktree current --url $url --json | ConvertFrom-Json
$page = $created.result.browserPageId
if (!$page) { throw 'No Orca tab' }

function Invoke-E01Browser {
    param([string]$Action,[string[]]$Options)
    $lines = & $cli $Action --page $page --expect-url $url @Options
    if ($LASTEXITCODE -ne 0) { throw "Browser $Action failed" }
    return ($lines -join [Environment]::NewLine)
}
function Read-E01Result([string]$Expression) {
    Invoke-E01Browser 'eval' @('--expression',$Expression) | ConvertFrom-Json
}
function Wait-E01State([string]$Expression) {
    $until = (Get-Date).AddSeconds(100)
    do {
        $state = Read-E01Result "({ready:Boolean($Expression),problem:document.querySelector('[role=alert]')?.textContent})"
        if ($state.problem) { throw $state.problem }
        if ($state.ready) { return }
        Start-Sleep -Milliseconds 350
    } while ((Get-Date) -lt $until)
    throw "Timed out waiting for $Expression"
}
function Select-E01Control([string]$Selector) {
    # Orca explicitly refuses unsent clicks during IME composition. Never replay an ambiguous click.
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        $result = & $cli click --page $page --expect-url $url --selector $Selector --json
        if ($LASTEXITCODE -eq 0) { return }
        if (($result -join ' ') -notmatch 'browser_user_composing|typing with an input method') {
            throw "Browser click failed for $Selector : $result"
        }
        Start-Sleep -Seconds 1
    }
    throw "Orca input still busy for $Selector"
}
function Save-E01Playback([string]$Revision) {
    Wait-E01State "document.querySelector('video')?.readyState>=2 && document.querySelector('video').currentSrc.startsWith('blob:') && JSON.parse(document.querySelector('pre').textContent).artifacts.at(-1)?.revision==='$Revision'"
    $scriptText = Get-Content -LiteralPath "$PSScriptRoot/browser-check.js" -Raw -Encoding utf8
    $check = Read-E01Result $scriptText
    if ($check.r -ne $Revision -or $check.frames.Count -ne 4) { throw 'Unexpected playback result' }
    [IO.File]::WriteAllText("$Output/$Revision.json", ($check | ConvertTo-Json -Depth 10))
    $captions = Read-E01Result (Get-Content -LiteralPath "$PSScriptRoot/caption-check.js" -Raw -Encoding utf8)
    if ($captions.revision -ne $Revision -or !$captions.frames.Count) { throw 'Missing caption check' }
    [IO.File]::WriteAllText("$Output/$Revision-captions.json", ($captions | ConvertTo-Json -Depth 10))
    Write-Output "$Revision playback verified"
}

& $cli snapshot --page $page --interactive | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Browser snapshot failed' }
Wait-E01State "document.querySelector('input[type=file]:enabled')"
Select-E01Control 'input[type=checkbox]'
Invoke-E01Browser 'upload' @('--selector','input[type=file]','--files',(Join-Path $dir 'a.mov')) | Out-Null
Wait-E01State "document.querySelector('.file small') && [...document.querySelectorAll('.file small')].some(e=>e.innerText.includes('1 ')) && document.querySelector('input[type=file]:enabled')"
Invoke-E01Browser 'reload' @() | Out-Null
Wait-E01State "document.querySelector('input[type=file]:enabled') && [...document.querySelectorAll('.file small')].some(e=>e.innerText.includes('1 '))"
Invoke-E01Browser 'upload' @('--selector','input[type=file]','--files',($files.FullName -join ',')) | Out-Null
Wait-E01State "document.querySelector('button.primary:enabled')"
$puts = Read-E01Result "performance.getEntriesByType('resource').filter(e=>e.name.includes('/parts/')).length"
if ($puts -ne 39) { throw "Expected 39 remaining PUTs, saw $puts" }
if ($Recovery) {
    . "$PSScriptRoot/recovery-check.ps1"
    if ($History) { . "$PSScriptRoot/history-check.ps1" }
    if ($Trial) { . "$PSScriptRoot/trial-check.ps1" }
    return
}
Select-E01Control 'button.primary'
Save-E01Playback 'r1'
# browser-check ends in the multitrack view. Apply the real cut there.
Select-E01Control 'main > .tools button:first-of-type'
Wait-E01State "document.querySelector('main > .tools strong')?.innerText.startsWith('r2')"
$empty = Read-E01Result "document.querySelector('video').readyState===0 && !document.querySelector('video').currentSrc && !document.querySelector('.cue,.subtitle') && document.querySelector('.review button').ariaPressed==='true'"
if (!$empty) { throw 'r2 still exposes the previous revision media' }
Select-E01Control 'main > .tools button:last-of-type'
Wait-E01State "JSON.parse(document.querySelector('pre').textContent).stale?.current==='r2'"
Select-E01Control 'header button:first-of-type'
Select-E01Control 'button.primary'
Save-E01Playback 'r2'
$record = Read-E01Result "JSON.parse(document.querySelector('pre').textContent)"
if ($record.stale.accepted -or $record.stale.received -ne 'r1' -or $record.artifacts.Count -ne 2) { throw 'Revision guard failed' }
[IO.File]::WriteAllText("$Output/browser.json", ($record | ConvertTo-Json -Depth 12))
foreach ($version in $record.artifacts) {
    $file = Join-Path $Output ($version.revision+'.mp4')
    $artifact = [Uri]::EscapeDataString($version.artifactId)
    Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$Port/api/v1/projects/synthetic-E01/artifacts/$artifact" -OutFile $file
    if ((Get-FileHash -LiteralPath $file).Hash -ne $version.sha256) { throw 'Digest mismatch' }
}
Write-Output "E01 PASS. Evidence directory $Output. Orca tab $page"
if ($Cancel) { . "$PSScriptRoot/cancel-check.ps1" }
if ($History) { . "$PSScriptRoot/history-check.ps1" }
if ($Trial) { . "$PSScriptRoot/trial-check.ps1" }
