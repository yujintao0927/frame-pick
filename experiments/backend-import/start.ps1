param(
    [Parameter(Mandatory)][string]$Runtime,
    [int]$Port = 18761,
    [string]$Python = "$env:TEMP/fp-m1-b2a4/Scripts/python.exe",
    [string]$MediaEnv = "$env:TEMP/fp-media-env"
)
$ErrorActionPreference = "Stop"
$env:FP_MEDIA_WORKER = (Resolve-Path "$PSScriptRoot/../../../media-engine/experiments/media-engine/worker.py").Path
$env:FP_MEDIA_PYTHON = (Resolve-Path "$MediaEnv/Scripts/python.exe").Path
$env:FP_FONT = (Resolve-Path "$MediaEnv/NotoSansCJKsc-Regular.otf").Path
$env:PATH = "$MediaEnv/ffmpeg-9.1-essentials_build/bin;$env:PATH"
& $Python -B "$PSScriptRoot/serve.py" --port $Port --runtime $Runtime
exit $LASTEXITCODE
