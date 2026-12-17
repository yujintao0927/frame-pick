# 导出试渲染输入 · 给媒体组的调用方法

仅用于本地合成 E01，不新增 HTTP 接口、不写业务库、不读取凭据或私人素材。普通 `POST P/jobs` 仍只接受无字幕 `r1`、`r2`；`r3`、`r4` 仍返回 `422 INVALID_EXPORT`，数据库只登记 `r1`/`r2` 成片。本工具从临时 PostgreSQL 读取固定 `r4`/`r3`/`r2` 快照和已登记的 `r2` 底片，输出单版试渲染请求 JSON 与底片。

## 一、生成输入

在 `backend` 仓库根目录操作，准备与 [E01.md](E01.md) 相同的本地媒体环境。需要 `FP_MEDIA_WORKER`（媒体组 `worker.py`）、`FP_MEDIA_PYTHON`、`FP_FONT` 和 PATH 中的 FFmpeg/FFprobe 9.1；合成源可由测试生成，也可把 `FP_E01_SOURCES` 指向已有十源目录（含 `manifest.json` 和十个 `*.mov`）。不设置 `FP_E01_SOURCES` 时会调用媒体工作区生成十份合成源。

```powershell
$py = "$env:TEMP/fp-m1-b2a4/Scripts/python.exe"
$env:FP_MEDIA_WORKER = (Resolve-Path ../media-engine/experiments/media-engine/worker.py).Path
$env:FP_MEDIA_PYTHON = "$env:TEMP/fp-media-env/Scripts/python.exe"
$env:FP_FONT = "$env:TEMP/fp-media-env/NotoSansCJKsc-Regular.otf"
$env:PATH = "$env:TEMP/fp-media-env/ffmpeg-9.1-essentials_build/bin;$env:PATH"
# 可选：已有合成源目录；不设则自动生成
# $env:FP_E01_SOURCES = "$env:TEMP/fp-sources-existing"
# 可选：共享契约目录，默认 ../architecture/contracts
# $env:FP_TRIAL_CONTRACTS = (Resolve-Path ../architecture/contracts).Path
$out = Join-Path $env:TEMP ("fp-trial-inputs-" + [guid]::NewGuid())
& $py -B experiments/backend-import/trial.py inputs $out
if ($LASTEXITCODE) { throw "Trial inputs failed" }
```

`inputs` 会启动一次全新的临时 PostgreSQL（Docker `postgres:16-alpine`，tmpfs，随机口令和端口），生成十份合成源并导入验证，执行真实 B1 `generate`、首秒剪辑 `r1 → r2`、真实媒体 worker 的 `r1`/`r2` 普通导出，再通过 `POST P/edits` 保存 `r3`、撤销得到 `r4`。随后验证 `r3`/`r4` 普通导出仍为 `422 INVALID_EXPORT`，且 `exports` 只有 `r1`/`r2` 两条成功登记。临时数据库、容器、运行目录在退出时自动清理，只保留请求的输出目录。

输出目录必须不存在，生成后包含：

| 文件 | 内容 |
|---|---|
| `base.mp4` | 临时库中已登记的 `r2` 无字幕成片字节，`sha256=5ebd663181e1…`，275 帧、528000 采样、音频摘要 `97e7584146a7…` |
| `r2.json` | 目标版本 `r2` 的单版试渲染请求 |
| `r3.json` | 目标版本 `r3` 的单版试渲染请求（`pdf` 显示“文件”） |
| `r4.json` | 目标版本 `r4` 的单版试渲染请求（撤销后显示“文牛”，快照仍为 `r4`） |

标准输出打印 JSON：`output`、`sourceArtifactId`（临时库真实 `exports.id`，保留在请求中）、`files`、三版 `plans`（`planId`）。

## 二、单版 JSON 约定

每份 `<rev>.json` 即该版本的完整试渲染输入，字段固定：

- `schemaVersion=1`、`projectId="synthetic-E01"`、`simulated=true`、`reviewOnly=true`。
- `jobId`：形如 `trial-r4-export-<32位hex>`，含目标版本和真实底片 ID，三版互不相同；媒体组必须原样用于回执。
- `revision`：目标字幕版本 `r2`/`r3`/`r4`；`baseVideoRevision` 恒为 `r2`。
- `sourceArtifactId`：临时 PostgreSQL 中已登记 `r2` 底片的真实 `exports.id`（不是样例占位 `clean-r2`/`trial-r2`）；回执必须原样返回。
- `planId`：`{project,base,profile,words,references,visible}` 按 ASCII 键递归升序、紧凑 UTF-8 JSON、中文不转义、无换行后的 SHA-256；与 architecture `caption-trial.json` 的 `r2`/`r3`/`r4` 对应值逐字节相同。
- `profileRef`、`mediaCase`、`displayText`、`lines`、`observedFrames`、`pcmSHA256`：与 architecture `caption-trial.json` 对应版本行一致。
- `project`：从临时库读取并已与 `caption-history.json`/`e01.json` 逐字段核对的固定快照（`r2` 无 `caption`，`r3`/`r4` 带单个 `pdf` `caption`）。
- `base`、`profile`、`words`、`references`、`visible`：与 architecture 绑定结构一致。`base` 保持固定样例描述符 `clean-r2` 以维持 `planId`；真实底片 ID 单独由 `sourceArtifactId` 保留，底片文件是 `base.mp4`。`references` 的 `pdf` 使用目标版本快照的 `caption`（`r2` 使用原模拟引用）。`visible` 每项含 `id`、`projectUs`、`frames`、`lines`，其中 `lines` 按 `displayText` 分行。
- `baseVideo`：固定为 `"base.mp4"`。

同包三版共享一个 `sourceArtifactId`。不同登记包即使底片字节相同，来源 ID 也不同。同包 `r2` 与 `r4` 成片字节相同，但 `revision`、`project`、`jobId`、`planId` 不同，不能互换回执或下载。

## 三、回执与校验

兼容架构 `211ff12` 的两种单版回执。紧凑格式包含以下 11 个请求字段和必填的 `result`，可附加 `download`。

```json
{
  "revision": "r4",
  "baseVideoRevision": "r2",
  "jobId": "trial-r4-export-<32位hex>",
  "planId": "...",
  "profileRef": "mock-footer-180p25-v1",
  "mediaCase": "r2-regular",
  "displayText": "第三步，复查 PDF 文牛是否能打开。",
  "lines": { "...": ["..."] },
  "observedFrames": { "...": [0, 10] },
  "pcmSHA256": "97e7584146a75556d8deef152e35cecc256e3dcc3c2ee0a01a5e2c461616ba3e",
  "sourceArtifactId": "export-<32位hex>",
  "result": {
    "jobId": "trial-r4-export-<32位hex>",
    "revision": "r4",
    "baseRevision": "r4",
    "planId": "...",
    "profileRef": "mock-footer-180p25-v1",
    "seq": 1,
    "state": "succeeded",
    "stage": "verify",
    "artifactId": "trial-r4-export-<32位hex>",
    "sha256": "<实算成片摘要>"
  }
}
```

`download` 若提供，必须是 `{"artifactId": 同 result.artifactId, "X-Revision": 目标版本, "ETag": "\"<sha256>\"", "sha256": "<sha256>"}`。

完整格式为媒体 `3447d29` 的 `report.json` 中一条 26 字段的 `runs` 行，另可分别附加 `result`、`download`。两种格式均拒绝多余字段。`receipt` 提取前检查报告顶层字段、生成与排列顺序、三行字段集合及来源。提取本身不代表视频通过验收。

从 backend 根目录复跑本机两套合成包。沿用上文的 `$py`。测试在临时目录提取完整行，每包每版分别用紧凑回执和完整行调用 `verify --video … --registration …`，不修改原包。

```powershell
$root = "$env:TEMP/fp-check-211ff12"
$env:FP_TRIAL_CONTRACTS = "$root/contracts"
$env:FP_TRIAL_PACKAGES = $root
& $py -B -m pytest -q experiments/backend-import/test_trial_packages.py
if ($LASTEXITCODE) { throw 'package replay' }

$p = "$root/b"
$video = (Get-ChildItem "$p/output/trial-r4-*-export.mp4").FullName
$row = Join-Path $env:TEMP ("fp-row-" + [guid]::NewGuid() + ".json")
& $py -B experiments/backend-import/trial.py receipt "$p/output/report.json" r4 $row
if ($LASTEXITCODE) { throw 'extract' }
foreach ($receipt in "$p/output/r4-receipt.json", $row) {
  & $py -B experiments/backend-import/trial.py verify "$p/input/r4.json" $receipt --video $video --registration "$p/ordinary"
  if ($LASTEXITCODE) { throw 'verify' }
}
```

`verify` 核对快照、计划、任务、底片来源、字幕、帧区间、音频摘要、逐版成片摘要和可选下载头。完整行还校验绑定、文件名、指标和逐字记录。传 `--video` 时实算 SHA-256，检查媒体标准文件名中的任务身份，视频旁有 `report.json` 时比对完整行的 26 个字段。省略视频只校验回执声明的摘要。相同字节本身不能证明版本或包归属。

`--registration` 额外读取请求旁的 `base.mp4`、普通导出的 `r2.json`、`r2-receipt.json` 和存在时的 `r2.mp4`，交叉检查来源、固定快照、任务、授权记录、渲染和验收证据。离线检查无法得知当前数据库是否已撤权。对像素指标的独立重算使用架构脚本，沿用上文媒体 Python、字体和 PATH。

```powershell
& $env:FP_MEDIA_PYTHON -B "$root/contracts/verify_caption_handoff_cross_test.py" "$root/media/experiments/media-engine" "$root/c" "$root/b" --receipt-dir "$root/b/output" --receipt-handoff "$root/b/input"
if ($LASTEXITCODE) { throw 'architecture cross-check' }
```

## 四、拒绝条件与边界

`trial.publish(db, contracts(), source, outdir)`（命令行内部使用同一校验）在写任何文件前检查：固定 `r2`/`r3`/`r4` 快照与共享契约逐字段一致；`refs` 在三版一致；逐源读取/渲染授权 `can_read`/`can_render`、owner/project/upload `ready`、授权版本 `version`、资产验证状态与 `epoch`、原件与预期/记录摘要、完整证据 `bindings`/`current`/`renderResult`/`verifyResult` 与登记结果 `result`/`digest`/`evidence` 全部通过；底片必须是 `state='succeeded'` 的 `r2` 产物且 ID 等于 `source`。任一变更或错版均拒绝且不创建输出目录。

边界：仅固定 E01 合成素材、固定 mock 字幕与固定媒体配置；不提供 HTTP 试渲染接口，不实现通用字幕渲染、断词修复或发布流程，也不改变普通 `r1`/`r2` 导出能力。
