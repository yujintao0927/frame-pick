# FP02/03 局部复核与源片定位

本机只读实验。前端、媒体与架构约定将文本复核和媒体定位分开。下列字段只用于对照现有样例，不新增接口、持久化命令或播放授权。

## 文本复核

AI `4ddcd72` 的 `editor_probe.py` 用模拟工程和绑定演示选择。按 `inputId` 回到本仓库 `eval/inputs.jsonl`，核对不含换行的输入行 SHA-256，再按 `segmentId` 找整句。对 UTF-8 紧凑 JSON 数组 `[segmentId, 原话]` 重算 `segmentDigest`。四字段引用和整句均须一致。应用本地选择前还要核对工程、基线版本、全部相关绑定的转录版本、资产和实例，暂缓也不能沿用过期引用。

| 样例 | 可展示的结果 | 播放边界 |
|---|---|---|
| E03 选择或暂缓 | “十份”和“十五份”保留原话。示例选 a 仅展示变化，暂缓保持原状 | 没有实例，不能据此判断事实或播放 |
| E02 局部换序 | a、b、d 变为 d、b、a，b 与 d 仍待确认 | 有模拟实例，无媒体授权 |

两例不读取 E01 媒体。相同字母、文字或模拟实例 ID 都不能跨样例定位。

## E01 的独立入口

先用 `check_e01` 和 `check_captions` 校验基准。测试中的选择只保留工程、版本、逻辑来源、授权资产、剪辑实例、转录引用与可选词 ID。时间取自当前模拟转录，实例取自指定快照。用 `imports` 对照来源和实际资产，按资产核对 `saved/current` 的读取权、权限版本、验证代次和成功可用状态。入选和渲染许可不能替代读取权。这里只计算坐标，实际交付前仍须由媒体侧复核当前版本和所覆盖来源的授权。

| 选择 | 半开区间结果 |
|---|---|
| a / db-13 / mock-a 的 cv，源 [1, 1.4) 秒 | r1 为 [1, 1.4)，重新选择 r2 为 [0, 0.4) |
| r2 的 sent 或 mock-a-cross 的 sent | 源 [0.6, 1) 已删或 [0.6, 1.12) 跨切点，均返回 `source-only`。不提供工程坐标、原片或链接，原片需另核授权 |
| 无词级选择，或已绑定词完全没有起止时间 | 回听整个保留实例。r2 的 a 为 [0, 1)，j 为 [1, 3)，不推断词界 |
| 旧工程版本、转录变更、未知词、残缺时间、失权、错误或重复实例 ID | 拒绝。即使只查已删词也先核权，同源复用须各有实例和转录绑定 |

1 倍速下，对完全保留的源区间两端加 `startUs - inUs`。不裁短跨切点的原话。重复实例、缺词时和失权为内存反例或对照，不改写工程。合成音为正弦音，逐帧条码和采样计数无法证明真人词界、听感或浏览器播放。

## 复跑

在 architecture 根目录使用已配置媒体依赖和 FFmpeg 的 Python。下例的 `$py` 为该解释器，`$root` 为已有 E01 合成回放根目录，含 `sources/manifest.json`、MOV、`evidence/bindings.json` 和 r1、r2 证据。MOV 采用实测绑定摘要，不能使用契约占位摘要。

```powershell
$work = Join-Path $env:TEMP ("fp-context-" + [guid]::NewGuid())
New-Item -ItemType Directory $work | Out-Null
git archive --format=tar -o "$work/ai.tar" 4ddcd72 experiments/ai-director eval
git archive --format=tar -o "$work/media.tar" d0fa31d experiments/media-engine
tar -xf "$work/ai.tar" -C $work
tar -xf "$work/media.tar" -C $work
$env:PYTHONPATH = (Resolve-Path contracts).Path
$ai = "$work/experiments/ai-director"
& $py -B contracts/source_context_test.py -v
& $py -B contracts/verify_editor_probe.py "$ai/editor_probe.py"
& $py -B -m unittest discover -s $ai -p test_editor_probe.py
& $py -B "$work/experiments/media-engine/test_source_context.py" $root
```

本机复跑包含 8 项架构测试、3 个文本预览、6 次整句核对、12 次摘要篡改拒绝、3 项 AI 测试和媒体的 9 个拒绝场景。媒体脚本另建临时目录写五份合成 WAV。a 的保留段为 48000 采样，a/j 接缝前后各 200 毫秒共 19200 采样。原回放目录只读。
