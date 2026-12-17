# FP04 · E01 模拟字幕与显示纠错

[跨端样例](../../contracts/captions.json)只读 [E01](../../contracts/e01.json) 的 `project`（r1）和 `editedProject`（r2）。两版使用同一组片段 a、j、g、d、h、i。r2 只删除 a 的源区间 [0,1000000)，工程由 12 秒变为 11 秒。字幕另存，未写入原工程、原编辑回执或导出任务。

**仅供复核。** 这里的词时来自 media-engine `37eabea` 的人工模拟。音轨是正弦测试音。原 E01 文字为“第三步，复查文件是否能打开。”样例为检验中英文混排和纠错，特意添加“ PDF ”和错字“文牛”，保留 `PDF` 两侧的空格。不得用这些词替换评测原话、训练数据或真人转录。

## 读取约定

| 样例字段 | 读取方式 |
|---|---|
| `projectId`、`simulated`、`reviewOnly` | 仅匹配 `synthetic-E01`，两个标记均为 true。工程版本从计划名对应的快照读取。 |
| `words` | 12 条模拟词或短语。`(transcriptRef, id)` 定位一条来源记录，`begin/end` 是源微秒，`text` 保留原始模拟文本。`mock-h` 是本例绑定到素材 h 的转录引用。实际绑定需查可信记录，不能靠拼接字符串。 |
| `references` | 9 条字幕。`id` 标识字幕，`clipId` 指向这次使用的片段实例，`transcriptRef` 与有序 `wordIds` 指向原词。`displayText` 是显示内容，`styleRef` 固定样式。本例片段 ID 恰好与逻辑素材名相同，不能借此把两个实例视为同一条。 |
| `cross` | 仅替换 a 的 4 条词和 4 条字幕引用。`mock-a-cross` 是独立的词时版本，不能混用 `mock-a` 的引用。媒体入口分别是 `simulate()` 配 `CUES` 和 `simulate(cross=True)` 配 `CROSS_CUES`。 |
| `plans` | 常规两版含全部可见字幕，`r2-cross` 只列 a。`visible.id` 回查对应引用。`wordProjections` 只摘录常规的 `file` 和跨切点的 `sent/cv`。完整 5 组投影可用下方报告校验复算。 |
| `correction`、`corrected`、`otherInstance` | 一次本地纠字意图、预期结果和同源不同实例的反例。`h-copy` 没有插入 E01。`pcmSHA256` 记录同一环境 r2 纠错前后解码音频的摘要。 |

## 时间和待核项

先用 `inUs <= begin < outUs` 判断词起点是否属于片段。属于时将源区间的两端减去 `inUs` 再加 `startUs`，右端最多到片段结尾。跨越任一切点用严格不等式 `begin < 切点 < end` 判断。输出时间和帧号均左闭右开，帧号从 0 开始。本例 25 fps，两端分别取 `ceil(工程微秒 / 40000)`。

| 场景 | r1 | r2 |
|---|---|---|
| 常规 `why` 和 `sent` | `sent` 的末端恰好是 1000000 µs | 两条均失锚，`orphanIds` 为 `["why","sent"]`，没有断词 |
| 常规 `cv` | 起点恰好是 1000000 µs | 工程 [0,400000)，帧 [0,10) |
| 跨切点 `sent` | 源 [600000,1120000) | 起点被删，`projectUs` 为空值，`cutWords` 为 `["sent"]`。保留原词待核，未把残余 120000 µs 单独显示 |
| 跨切点 `cv` | 源 [1120000,1400000) | 工程 [120000,400000)，帧 [3,10)，前 3 帧无字幕 |
| j 的 `job` | 帧 [50,83) | 帧 [25,58) |
| h 的 `pdf` | 工程 [8137000,9917000)，帧 [204,248) | 工程 [7137000,8917000)，帧 [179,223) |
| i 的 `end` | 帧 [253,300) | 帧 [228,275)，不多显示尾帧 |

`orphanIds` 指字幕 ID，`cutWords` 指词 ID，详细归属看 `wordProjections`。原 E01 没有这层模拟字幕，其回执 `orphanIds` 仍为空。多词字幕若只剩部分锚点，本实验整条留待复核。断词补救、自动拆句、重新转录后的迁移与正式发布条件均待产品和各组确认。

## 纠字边界

`correction` 沿用命令组结构，在 r2 上用 `correctCaption` 把“第三步，复查 PDF 文牛是否能打开。”显示成“第三步，复查 PDF 文件是否能打开。”仅 `displayText` 改动。`file` 的原文仍为“文牛”，源 [930000,1200000) 未动。它从 r1 的工程 [8930000,9200000) 前移到 r2 的 [7930000,8200000)，移动来自剪辑。纠字前后均使用 r2 的 h 片段和同一音轨。

- 前端可按工程、`baseRevision`、`captionId`、`clipId`、`transcriptRef` 和有序 `wordIds` 核对选中目标。换片段、换转录、丢锚或收到旧版本结果时保留待核提示，不按同源、同字或相同时间猜测目标。
- 若后续接入写入接口，服务端仍需在编辑事务内校验权限、锁定、当前版本、实例归属、原词及命令范围，复用[重放和冲突规则](recovery.md)。本例没有新增 HTTP 接口，没有创建 r3，未验证保存、撤销或并发纠错。
- 媒体实验以同版无字幕成片为基线，预览画面经过代理，导出画面直接叠字。试验验证了样片内的字幕变化，未接入正式导出 worker。测试音无法验证 ASR、真人口型和听感。

## 复跑与证据

在 architecture 根目录用标准库运行 `python -B contracts/check.py` 和 `node contracts/check.mjs`。两端各接受 4 组正例，拒绝 198 个反例。其中 [50 个字幕反例](../../contracts/captions-reject.json)覆盖词时、错绑、旧纠错、越界、切点、显示以外的改动和摘要不符。两端只比较样例数据，不解码视频。

**可选实测。** 采用 media-engine `37eabea` 的 `experiments/media-engine/README.md` 所述环境和字体，使用 FFmpeg/ffprobe 9.1。按该分支 `experiments/media-engine/e01/README.md` 的第三轮命令生成本地合成 `$work/evidence`，或复用[架构回放](e01.md)的 `run/replay`。将其绝对路径记作 `$evidence`。从 architecture 根目录执行以下 PowerShell 命令，`$py` 指向媒体实验虚拟环境的 Python。

```powershell
$log = & $py -B ../media-engine/experiments/media-engine/test_captions.py "$evidence"
if ($LASTEXITCODE -ne 0) { throw "字幕样片实验失败" }
$out = $log[0]
& $py -B contracts/verify_caption_report.py "$out/report.json" "$evidence"
```

媒体脚本逐帧识别已知字形，记录两路 `observedFrames`。架构[复核脚本](../../contracts/verify_caption_report.py)独立核对工程与基线摘要、复算全部词和字幕投影，对照报告中的实测帧区间，另用 FFmpeg 将两份基线和十份样片解码为单声道 f32le，按版本逐字节比较。不同环境复跑时以同次基线为准。

本轮从 `37eabea` 独立复跑，r1 常规和跨切点共 4 份，每份 576000 个采样。r2 常规、跨切点和纠错共 6 份，每份 528000 个采样。共检查 2850 个视频帧，音频均与各自基线一致。纠字前后 r2 的 PCM 摘要均以 `97e7584146a7` 开头。另在临时副本将字幕错绑到 j、把实测起点推迟一帧、保持报告不变却将音轨静音，分别在计划、帧区间和实际解码比较时被拒绝。
