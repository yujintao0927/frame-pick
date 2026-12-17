# E01 从 B1 决策到成片

## 第三轮联调

按 [隔离环境](../README.md) 配置 $py、FP_FONT 及 FFmpeg。PowerShell 从 media-engine 根运行。仅生成十份素材时只需前两行，不依赖其他分支。输出目录必须不存在。完整回放额外读取 ai-director e1796b1 和 architecture 的 contracts/e01.json，所有产物均写到本机临时目录。

```powershell
$work = Join-Path $env:TEMP ("fp-m3-" + [guid]::NewGuid())
& $py -B experiments/media-engine/e01/generate.py "$work/sources"
$ai = '../ai-director/experiments/ai-director'
& $py -B "$ai/director.py" "$work/b1" --inputs eval/inputs.jsonl
& $py -B "$ai/clips.py" "$work/b1/B1.jsonl" "$work/b1/project.json"
& $py -B experiments/media-engine/e01/replay.py "$work/sources" ../architecture/contracts/e01.json "$work/b1/project.json" "$work/evidence"
& $py -B experiments/media-engine/test_worker.py
```

生成器按 eval/inputs.jsonl 的 E01 顺序 h c a g d i b f j e 写入 10 个 MOV，逐一解码检查 50 帧后才生成 manifest.json。sources 以逻辑源 ID 为键，包含 ref、digestRef（文件 SHA-256）、assetId（此处同逻辑 ID）、inUs、outUs、durationUs、text 和 toneHz。联调按 sourceId 查项目绑定，替换成实际 assetId，使用可信摘要，不按上传位置匹配。脚本用架构样例的乱序 ID 与实测摘要形成 evidence/bindings.json，未生成授权数据。

| 版本 | 源帧段（含两端，按播放顺序） | 视频帧 | 单声道采样 |
|---|---|---:|---:|
| r1 | a、j、g、d、h、i 各 0–49 | 300 | 576000 |
| r2 | a 25–49，j、g、d、h、i 各 0–49 | 275 | 528000 |

手动编辑采用共享契约的 rippleDelete，删除 a 的源 [0,1000000) 微秒。回放加载 editedProject，未在媒体端实现命令系统。r2 中 j 从 1 秒开始，补充 d 位于 [5,7) 秒。逐帧条码与独立预期一致，230 个 100 ms 音频窗口的主频全部匹配。条码读取灰度帧 y=8，x=16+32i，i 从 0 到 9，亮度大于 128 记 1，低位在左。高四位 a=1 至 j=10，低六位是源帧序号。

### FP02 / FP03 源片与剪后上下文对照

复用上面已有的 `$work/sources`、`$work/evidence` 和可信架构契约。测试只在新临时目录写出 WAV，不创建语音。独立 PowerShell 会话内运行：

```powershell
$env:PYTHONPATH = (Resolve-Path ../architecture/contracts).Path
& $py -B experiments/media-engine/test_source_context.py $work
```

先用架构的 `check_e01` 核对快照、绑定、授权与验证代次。仅 a、j、g、d、h、i 有本算例的有效授权。再按逻辑源、实际资产、实例和半开区间对照本机 bindings、manifest、render 请求与文件摘要。契约占位摘要不用于校验 MOV。未采用的 f 虽在清单内，缺授权时不解码。撤销读取、权限或验证代次变化、缺授权、错资产、错来源、错实例、空区间和越界均拒绝。

| 输出 WAV | 时间坐标（秒） | 48 kHz 单声道样本数 |
|---|---|---:|
| a-source | 源 a / db-13 全段 [0,2) | 96000 |
| a-cut-context | 源 a 删除边界两侧 [0.8,1.2) | 19200 |
| a-retained | 源 a [1,2)，对应 r2 实例 a [0,1) | 48000 |
| r2-a-j | 剪后 r2 [0.8,1.2)，330 Hz 切至 600 Hz | 19200 |
| g-source | 源 g / db-55 全段 [0,2)，对应 r2 [3,5) | 96000 |

无词时只定位完整源段或完整保留实例。已删首秒与跨删除边界的完整上下文只能在授权源上回听。两个相同源区间的实例另做纯映射对照，按实例 ID 分别落到第 1、2 秒。模拟词 `mock-a/cv` 源 [1,1.4) 投影至 r1 [1,1.4)、r2 [0,0.4)，仅验证时间计算。测试音没有真人发音，无法验证词界、听感或浏览器寻址。源内恒定纯音无法区分前后秒，时间依据为逐帧条码及采样区间。

### 播放前复核旧定位与授权变化

沿用上面的环境、可信契约和回放目录，执行 `& $py -B experiments/media-engine/test_playback_access.py $work`。仅在实验内模拟播放时的源时间授权窗口及权限版本变化，不修改契约或 worker。

同一实例 a 的源 [1.2,1.6) 秒在 r1 对应工程 [1.2,1.6)，r2 对应 [0.2,0.6)。即使源区间仍保留，旧版本缓存也拒绝。仅把旧映射改标为 r2 同样拒绝。已删区间不能通过工程回听入口自动切到原片。授权收窄时左右越界均拒绝，不自行截短。本地合成例的工程固定为 synthetic-E01，权限版本与验证代次须匹配契约 saved。仅按当前授权刷新缓存仍拒绝，不能改写固定版本引用。

18 个拒绝用例先于任何媒体摘要读取和解码执行，逐次断言媒体读取回调、Python 文件打开和子进程启动次数为零，含撤权、验证失效及无授权的 f。拒绝数字 1 冒充 usable 布尔真、浮点权限版本和浮点验证代次。另在读取回调内撤销权限，读后再次校验，丢弃迟到结果。随后用原始完整授权独立校验 a 的摘要和全片。五次有效定位用 FFmpeg 实际寻址，逐帧核对条码并逐样本比对 PCM。r1 全段 50 帧，r2 保留 25 帧，上述子段在两版及有效的收窄窗口内均为源帧 30–39、19200 个采样。仅验证本地实验入口，不覆盖线上鉴权、并发撤权或解码器内部预读。

### 跨接缝、迟到结果与缓存

沿用同一环境执行 `& $py -B experiments/media-engine/test_playback_seam.py $work`。按显式选中的 r2 算半开交集，不以最新 head 代替选择。工程 [0.8,1.2) 秒覆盖 a / db-13 源 [1.8,2) 和 j / db-76 源 [0,0.2)。逐样本对比两段源 PCM，合计 19200 个采样，条码依次为 a 45–49、j 0–4。这里直接读取已有 MOV，未重编码或导出。模拟播放时只要求实际覆盖源的读取授权、绑定及验证有效，五个正例均显式将覆盖源 canRender 设为 false。单独原片入口仍需另核读权限，本实验不从工程请求自动切到原片。

| 变化时点 | 拒绝次数 | 实际读取 |
|---|---:|---|
| 初始或预检通过后、打开前 | 20 | 零打开、零子进程，含左右各跨一个音频采样 |
| 两段之间 | 2 | 只读了 a，整段丢弃 |
| 解码后、交付前 | 9 | 已读 a 和 j，确认暂存文件非空后丢弃 |
| 已有缓存，初检时或命中后 | 18 | 不再读源，删除对应缓存条目 |

逐项改变 a 或 j 读取权限、所选版本、权限版本、验证代次、资产绑定或上述三项字段类型。每次失败均检查零交付、对应缓存清空、尝试目录清理。另核对 [0,1)、[1,3)、[0.8,1)、[1,1.2) 在另一侧撤权时仍只读覆盖源，以及有效缓存命中不重读。实验用同步回调固定变化时点，不证明线上原子性、正在运行的解码可被撤回或已交付内容可收回。

### 临时库撤权与实际解码联验

使用同级 backend（本次联验 fe78c7f）的 `test_source_context.py` 提供的 `isolated_import` 和 `fresh_span`。本机须已有 postgres:16-alpine 镜像和后端实验依赖。下例在独立 PowerShell 会话从媒体根目录运行，沿用第三轮的 `$work` 和 FFmpeg PATH。仅传合成源目录，数据库由后端测试夹具创建和销毁。

```powershell
$env:FP_E01_SOURCES = Join-Path $work sources
$env:FP_TRIAL_CONTRACTS = (Resolve-Path ../architecture/contracts).Path
$env:PYTHONPATH = "$env:FP_TRIAL_CONTRACTS;$env:TEMP/fp-media-env/Lib/site-packages"
& "$env:TEMP/fp-m1-b2a4/Scripts/python.exe" -B experiments/media-engine/test_playback_backend.py
```

解码后和缓存命中后各用一个新临时库。固定 r2 的 snapshot、refs 提供工程快照、实际资产号、代次与 MOV 摘要。每次复查都调用后端新只读事务，核对全部覆盖源的定位。后端只返回坐标，合成源的本地读取由本实验单独授权。核对 19200 个采样与 10 帧条码后，由另一连接提交 j 撤权。两次均实测 ACCESS、无交付、对应缓存及临时文件清空。缓存命中时没有再次解码。恢复读取并递增权限版本后，旧 r2 跨缝请求仍报 SOURCE_CHANGED，仅 a 的区间仍能定位。此实验不提供线上交付与撤权的原子性保证。

### 用真实请求复跑单个阶段

evidence/r1 和 r2 内各有 project.json、render.request.jsonl、render.events.jsonl、render/video.mp4、verify.request.jsonl、verify.events.jsonl 和 frames.json。以下例子重放 r2 渲染。独立 verify 以渲染目录为输入，使用后端重算的成片摘要、计划时长和全新尝试目录。协议约束见 [worker 说明](../../../docs/media-engine/worker.md)。

```powershell
$attempt = New-Item -ItemType Directory -Path "$work/retry"
Get-Content -Raw "$work/evidence/r2/render.request.jsonl" | & $py -B experiments/media-engine/worker.py --inputs "$work/sources" --attempt $attempt.FullName
```

两版实测均用独立进程完成 render 和 verify。另经 backend 的 processing.invoke 回放，四个终态与原始 JSONL 对应一致。反例将 g 引用改指试音 e，保留 g 的可信摘要，render 返回 DIGEST_MISMATCH，调用器拒绝。截半 r2 并重新计算文件摘要，verify 仍以 DECODE_FAILED 拒绝。若文件与摘要同时被错误绑定，通用解码无法识别语义错源，需后端复核绑定、授权与验证代次。本地回放没有写数据库，也未覆盖浏览器及真人素材。

## 第二轮整段基线

使用 [媒体实验环境](../README.md) 和 ai-director 工作区。仅使用仓库的合成文字。B1 由 3d5fba8 的 director.py 生成，clips.py 和 e01-sources.json 由 ai-director 提供。运行前确保该目录包含这三个文件。PowerShell 在 media-engine 仓库根目录执行。

```powershell
$ai = '../ai-director/experiments/ai-director'
$out = Join-Path $env:TEMP ("fp-b1-" + [guid]::NewGuid())
& $py -B "$ai/director.py" $out --inputs eval/inputs.jsonl
& $py -B "$ai/clips.py" "$out/B1.jsonl" "$out/project.json"
& $py -B experiments/media-engine/e01/test_e01.py "$ai/e01-sources.json" "$out/B1.jsonl" "$out/project.json"
```

## 验收与实测

- 先校验输入行摘要、方法、无待确认项、分组完整性、工程顺序和时长。仅支持本例 1 倍速整段。按上传序 h c a g d i b f j e 绘制十段中文测试图，帧顶端十位条码的高四位代表字母序号，低六位代表帧号。每段 [0,2000000) 微秒、25 fps、320×180，配不同正弦音。
- 拼接清单直接取 project.clips。独立验收按 B1.order 比对解码帧，另按 E01 允许的两种顺序检查内容约束。目录内保留 e01.mp4 和逐帧 receipt.json。媒体端不参与选片。
- 直接使用交接工程实测 a j g d h i，每段 0–49，300/300 帧相同，成片 12 秒、576000 个采样。试音 e、未完成 b、反义 c、另一遍 f 各零帧。g 一次，d 在 [6,8) 显示个人贡献补充。
- 独立复跑与交接文件 SHA-256 相同。B1.jsonl 为 `66f4e026f49c228eea6e33ce8469b0bc4789a18ecf20fd0965d0e86dbb646b8f`，project.json 为 `27acc76e7aa5b92d512e789b580d910a62872c40a6cdd78ca229576f57838374`。换行差异可影响文件哈希。
- 仅验证合成文字决策与帧执行的连接，未测试 ASR、真人表达、音素对齐或自然度。
