# FP04 / FP08 · 单版 JSON 的离线字幕试渲染

**命令读取后端导出的三个单版 JSON 和同一份无字幕 r2 底片，重算计划后倒序生成 r4、r3、r2 三份独立样片。** 输出文件按各自 `jobId` 命名；即使 r4 与 r2 画面逐字节相同，也各自保留版本快照、计划、任务和实际底片 ID。仅使用本地合成 E01 与测试音，不调用服务、数据库、凭据或外部网络。

## 输入

`caption_trial.py` 读取一个交接目录，其中包含 `r2.json`、`r3.json`、`r4.json` 与 `base.mp4`（可用 `--base` 另指底片）。每份单版 JSON 至少包含：

- `project`：该版完整工程快照。r2 不带 `caption`；r3、r4 带单个 `caption`，显示文字分别为“文件”和撤销后的“文牛”。
- `base`：r2 底片描述，保留实验固定值（`revision=r2`、275 帧、528000 采样、文件与解码 PCM 摘要）。
- `profile`：固定配置 `mock-footer-180p25-v1`、媒体提交 `37eabea`、320×180、25 fps、`export`、CRF 16、15 像素字体与字体摘要。
- `words`：12 个模拟词。
- `references`：9 条模拟引用。可以是原模拟引用，也可已是目标版引用；存在 `project.caption` 时按字幕 `id` 覆盖对应引用，并校验锚点字段未变。
- 可选元数据 `jobId`、`planId`、`profileRef`、`baseVideoRevision`、`sourceArtifactId`、`mediaCase`、`visible`、`displayText`、`lines`、`observedFrames`、`pcmSHA256`。出现时逐项与重算结果比对，均不替代独立解码验收。

`sourceArtifactId` 是实际底片 ID；缺省时取 `base.artifactId`。该 ID 原样写入报告顶层和每版结果，不被实验底片标识 `clean-r2` 替换。`planId` 仍只按输入 `base`、`project`、`profile`、`words`、目标版 `references` 和重算 `visible` 的规范 JSON 求 SHA-256；输入 `planId` 不符、字体不符、底片摘要不符、版本快照被改或引用锚点不符均拒绝，输入验收失败时不创建输出目录。

## 倒序生成与逐字验收

对每个目标版本复用 `captions.compile_cues` 从快照、词、引用和底片配置重算计划与换行，再由 `captions.render` 从无字幕 r2 底片独立叠字并按 `export` 配置编码。固定按 `r4 → r3 → r2` 执行，报告 `runs` 按契约顺序 `r2 → r3 → r4` 排列，`generated` 记录实际生成顺序。每份样片单独检查：

1. 严格全解码 11 秒、275 帧、528000 采样，逐帧读回顶部十位条码；解码音频摘要必须等于底片 `97e7584146a7…`，底片在渲染前后保持原摘要。
2. 用候选字形模板在底部字幕带逐帧匹配，独立测出 7 条字幕区间，必须等于计划区间 `[0,10) [13,25) [25,58) [78,115) [135,170) [179,223) [228,275)`；字幕区域外无亮笔画。
3. 逐字检查 62 个非空白字符的笔画覆盖率，每字在应显示的每一帧都不得低于 0.90。
4. 在“文牛/文件”49 个差异笔画像素上分别对照旧字与新字模板：r2、r4 须匹配旧字（撤销后与 r2 成片摘要相同），r3 须匹配新字并拒绝旧字；r3 与 r2 成片摘要不同，三版 `planId` 互不相同。

本机复跑结果与 architecture 样例一致，并用 architecture 的只读 `inspect_video` 对三份样片逐字复核得到相同指标：

| 版本 | `planId` 前缀 | 成片摘要前缀 | 最低 IoU | 旧字匹配 | 新字匹配 | 逐字最低覆盖 |
|---|---|---|---:|---:|---:|---:|
| r2 | `c9c6eed97abc` | `306d16c910c8` | 0.9566 | 1.0000 | 0.0000 | 0.9821 |
| r3 | `a0477e9d8ea4` | `a99fd2efcc3e` | 0.9489 | 0.0204 | 0.9796 | 0.9821 |
| r4 | `929f7bae3039` | `306d16c910c8` | 0.9566 | 1.0000 | 0.0000 | 0.9821 |

## 复跑与样片位置

按[媒体环境](../../experiments/media-engine/README.md)准备 Python 3.10、FFmpeg/ffprobe 9.1、NumPy、Pillow、psutil 和指定字体。设置 `$py`、`$env:FP_FONT` 与 FFmpeg PATH 后，在 media-engine 根目录执行：

```powershell
# 合成对照、模拟后端交接和预期拒绝；脚本打印本次临时目录
& $py -B experiments/media-engine/test_caption_trial.py "$work/evidence"

# 直接读取后端交接目录并生成三份样片；不传输出目录则新建并打印临时目录
$out = Join-Path $env:TEMP ("fp-trial-handoff-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $out | Out-Null
& $py -B experiments/media-engine/caption_trial.py "$handoff" $out
```

`$work/evidence` 为 E01 回放目录（含 `r2/project.json` 与 `r2/render/video.mp4`）。测试中的交接目录结构与 backend `test_trial.py` 约定的 `input/` 相同：`base.mp4` 加 `r2.json`、`r3.json`、`r4.json`；模拟后端用例使用动态 `sourceArtifactId` 与三个不同 `jobId`，验证实际 ID 和任务名被保留。也可把真实后端交接目录作为第二个参数传给测试：`test_caption_trial.py "$work/evidence" "$handoff"`。

输出目录含 `report.json`、共享底板 `mock.png`、每版 7 张字幕叠加图，以及三份 `$jobId-export.mp4` 样片。`report.json` 的 `runs` 每项保留 `binding`、`planId`、`jobId`、`sourceArtifactId`、`displayText`、`lines`、`expectedFrames`、`observedFrames`、`pcmSHA256`、`sha256`、`file`、`minIoU`、`changedPixelsMatch`、`oldChangedPixelsMatch`、`newChangedPixelsMatch`、`glyphCount`、`minGlyphCoverage`、`weakest` 和全部 62 个字符的 `glyphs`，可直接交 architecture 复算 `planId` 并逐字验收。

## 单版紧凑回执

后端输入提供的 `schemaVersion`、`projectId`、`simulated`、`reviewOnly`、`baseVideo` 必须分别为整数 1、`synthetic-E01`、布尔真、布尔真和 `base.mp4`。这些字段允许旧输入省略。三版均验收通过后，另外输出 `r2-receipt.json`、`r3-receipt.json`、`r4-receipt.json`。每版保留 11 个绑定与观测字段、`result` 和 `download`。其中 `result.baseRevision` 跟随目标版本，`baseVideoRevision` 固定为 r2。下载头为离线校验值，不代表已发布。

用后端环境的 Python 和支持紧凑回执的 `trial.py` 逐版复算文件摘要，设置 `FP_TRIAL_CONTRACTS` 指向对应的离线 contracts 目录。

```powershell
foreach ($rev in 'r4','r3','r2') {
    $job = (Get-Content "$handoff/$rev.json" -Raw -Encoding utf8 | ConvertFrom-Json).jobId
    & $backendPy -B $trial verify "$handoff/$rev.json" "$out/$rev-receipt.json" --video "$out/$job-export.mp4"
    if ($LASTEXITCODE) { throw "verify failed $rev" }
}
```

本机两组后端合成交接均通过三版联验。用 r2 回执冒充同摘要 r4、跨组替换 r2 回执、给 r3 传 r2 视频、篡改 ETag、用布尔值替换序号、增加未知字段均被拒绝。媒体测试另核对 `worker.py`、`run.py`、`streaming.py`、`timeline.py` 四份指纹。仅覆盖合成 E01 与模拟词时，未验证真实转录、OCR、任意字体、HTTP 服务或正式发布链路。

## E01 并行读回复核

针对前端 `9da4ac4` 的 api-audit 第 4 节，在 Windows、FFmpeg 9.1 下对同一条 2 秒 E01 合成源分别单跑和双路同步跑一次。每路依次调用 `render.generate_source` 和 `render.readback`，两阶段分别同步起跑，按任务、尝试及阶段捕获 stderr 和退出码。约每 2 ms 采样子进程线程数，用 GetPerformanceInfo 的提交上限减已提交量计算系统余量。

| 路数 | FFmpeg 进程峰值 | 生成线程合计峰值 | 读回线程合计峰值 | 系统提交余量最低 MiB |
|---|---:|---:|---:|---:|
| 1 | 1 | 42 | 87 | 5287 |
| 2 | 2 | 84 | 174 | 5203 |

六次 FFmpeg 调用均退出 0、stderr 为空，三份 MOV 摘要相同，每份 50 帧条码均正确。未复现资源不足。未模拟完整服务与十源混跑，无法判定 U、V 是否同因。保留原线程参数和校验。
