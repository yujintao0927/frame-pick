# FP04 / FP08 · 固定版本的字幕试渲染

**相同文件可以对应不同版本，但回执不能互换。** 从[字幕历史](caption-history.md)分别读取 r4、r3、r2，给同一份无字幕 r2 底片独立叠字。实测 r4 和 r2 文件逐字节相同，分别绑定不同的工程快照、计划、任务和下载版本。三份都是本地合成的复核样片。

[样例](../../contracts/caption-trial.json)不会发送给服务或 worker。`result`、`download` 和到达顺序是模拟数据，文件、字形区间和音频摘要来自实际读回。普通导出仍只支持无字幕 r1、r2，`POST P/jobs` 请求 r3 或 r4 仍返回 422 `INVALID_EXPORT`，不能用 r2 的下载替代。

## 如何核对一份回执

1. **选定来源。** `base` 固定实验用底片标识 `clean-r2`、文件 SHA-256、解码音频 SHA-256、275 帧和 528000 个采样。先对照磁盘的 `r2/project.json` 与 [E01](../../contracts/e01.json) 的 `editedProject`，再校验底片及字体文件。`baseVideoRevision` 始终是 r2。`revision` 决定使用哪版字幕，`result.baseRevision` 与 `result.revision` 都要等于该目标版本。
2. **固定计划。** r2 使用[原模拟引用](../../contracts/captions.json)，r3 和 r4 只替换 `pdf` 的引用，保留全部原词及有序锚点。`profileRef=mock-footer-180p25-v1` 只用于本实验。配置包含媒体提交 `37eabea`、320×180、25 fps、原底片叠字路径 `export`、CRF 16、样式、15 像素字体及字体摘要。不同配置不能借用旧计划。
3. **核对内容。** 按 `id` 对照七条字幕的逐行文字、工程时间与实测 `observedFrames`。帧号从 0 开始，区间左闭右开。`pdf` 在 [179,223) 出现，必须保留 `PDF` 两侧空格。原先失锚的 `why`、`sent` 均不得出现。核对逐帧来源、PTS、采样数和完整音频摘要。仅帧数相同无法说明字幕正确。
4. **过滤回执。** `runs` 按 r2、r3、r4 排列。`view` 为 r4 的 `trial-r4`，已知序号 2。`arrivals=[1,2,0,2]` 是各行终态的到达顺序。旧 r3、r2 的序号分别为 8、99，也不能抢占 r4。仅接收位置 1 的 r4 序号 4，拒绝随后的重复事件。任务序号只在同一任务内比较。
5. **核对下载。** 以选定版本、`jobId`、`planId` 和 `profileRef` 核验已验收的成功回执。`artifactId` 在此例与任务同名。下载的 `artifactId`、`X-Revision`、带双引号的 `ETag` 及实算 SHA-256 都要匹配。文件摘要相同只能说明字节一致，版本归属还依赖可信的任务与计划记录。

本例的 `planId` 取对象 `{project,base,profile,words,references,visible}` 的 SHA-256。`project` 为完整目标快照，`words` 是 12 个模拟词，`references` 是对应版本的 9 条引用。`visible` 取常规 r2 计划中每条的 `id`、`projectUs`、`frames` 加当前 `lines`。对象的 ASCII 键递归升序，数组保序，紧凑 UTF-8 JSON，中文不转义，不加换行。该约定仅供两种语言重算这份样例，不能充当来源认证。

## 三份样片和一个故障

| 目标版本 | 显示 | 计划摘要前缀 | 文件摘要前缀 | 整句最低 IoU | 纠字差异区最低匹配率 |
|---|---|---|---|---:|---:|
| r2 | 文牛 | `c9c6eed97abc` | `306d16c910c8` | 0.9566 | 1.0000 |
| r3 | 文件 | `a0477e9d8ea4` | `a99fd2efcc3e` | 0.9489 | 0.9796 |
| r4 | 文牛 | `929f7bae3039` | `306d16c910c8` | 0.9566 | 1.0000 |

无字幕底片摘要以 `5ebd663181e1` 开头。三份样片各 11 秒，48 kHz 单声道 f32le 解码摘要均与底片一致，前缀 `97e7584146a7`。三版共 825 帧。另用前端 `967a9c8` 的 `captionPlan`、`newer` 和 `verifiedBlob` 在 Node 中对照三版快照、行文、帧区间和模拟响应。将 r2 的响应交给 r4 时即使字节相同也被拒绝，保留 r4 响应头换入 r3 字节也被拒绝。此处没有对外提供试渲染 HTTP 服务。

**漏字反例。** 编码前把 r3 第二行“是否能打开。”的句号改为同宽全角空格，保留原有计划作为验收依据。整句模板最低 IoU 仍为 0.9391，原来的 0.90 门槛及帧区间检查均通过，但句号的 9 个笔画像素全部消失。补充检查按固定字体的字符宽度划分每行，在每个应显示的帧上统计各非空白字符目标笔画中亮度超过 128 的比例。每版 62 个非空白字符最低为 0.9821，故障样片为 0，低于实验阈值 0.90。另单独比较“牛”和“件”不同的笔画像素，防止把原文当作已纠错。

## 只读交接校验

backend `2e8173a` 的 `trial.py inputs` 产出 `base.mp4` 与 `r2.json`/`r3.json`/`r4.json`，media-engine `3447d29` 的 `caption_trial.py` 读取该交接目录并产出 `report.json` 与三份 MP4。[只读入口](../../contracts/verify_caption_handoff.py)直接读取这两组实物与可选 backend 普通导出登记证据，不调用 render/encode，不改写任何输入。

```powershell
& $py -B contracts/verify_caption_handoff.py "$media" "$handoff" "$media_out" `
  --registration "$ordinary" --font $env:FP_FONT
```

- 单版 JSON 固定 22 字段，逐字段核对目标版本快照、底片、配置、12 个模拟词、9 条引用、分行、帧区间与 PCM 摘要；再用媒体 `compile_cues` 重算计划与 `planId`。三版 `jobId` 与 `planId` 互不相同，`sourceArtifactId` 指向同一真实 r2 成片 ID（拒绝占位 `clean-r2`）。
- 实算 `base.mp4` 的文件摘要并解码核对 275 帧、528000 采样及 PCM 摘要。传入 `--registration` 时另核对 backend ordinary `r2.json`/`r2-receipt.json` 的登记任务、快照、渲染/验证回执、底片 ID 与摘要；目录内有 `r2.mp4` 时也核摘要。
- 核对 media `report.json` 顶层、生成顺序与 r2/r3/r4 的 `jobId`、`planId`、`sourceArtifactId`、`profileRef`、`mediaCase`、`binding`、文件名 `$jobId-export.mp4` 与 SHA-256。实际解码三份 MP4，核对逐帧读回、整句 IoU、旧/新字差异像素匹配、62 个非空白字符的逐字笔画覆盖与 PCM；报告指标和全部 `glyphs` 必须与复算一致。r2 与 r4 字节相同，但版本、任务、计划和文件归属不能互换；r3 必须与 r2 不同。
- 输出目录内有独立回执 `r2-receipt.json`/`r3-receipt.json`/`r4-receipt.json` 时，或通过 `--receipts` 另指目录时，三份必须齐全并逐版核对版本、任务、计划、底片 ID、`result`/`download` 与实际成片摘要；支持媒体独立回执的紧凑形状（11 字段加 `result`、可选 `download`）和后端 `receipt` 提取的 26 键报告行。只留部分回执或换成其他包的回执均拒绝。

用已有 37eabea 样片、E01 r2 底片和 backend 实际 ordinary `r2.json`/`r2-receipt.json` 的只读副本跑 [负例回归](../../contracts/verify_caption_handoff_test.py)：

```powershell
& $py -B contracts/verify_caption_handoff_test.py "$media" "$samples" "$base" `
  --registration "$ordinary" --font $env:FP_FONT
```

`$samples` 含三份 `trial-r*-export.mp4`、`fault-no-stop-export.mp4` 和旧报告；脚本只在临时目录复制这些现有字节并组装 media 报告形状的夹具，不重编码。本次 1 个正例通过且夹具文件摘要未变，38 个负例按预期拒绝：漏标点（整句模板和完整入口均以句号逐字覆盖 0 拒绝）、错计划、错快照、错底片、错配置、错帧、错 PCM、错绑定、r2/r4 同字节回执/文件混用、登记不一致、缺文件和指标篡改等。

**跨库串用反例。** main 用同一组提交生成的 `fp-main-4eae506-c` 与 `fp-main-4eae506-b` 都含 `ordinary/`、`input/`、`output/`，两份底片字节摘要同为 `5ebd663181e1…`，登记 ID 分别为 `export-0be5…` 与 `export-d12e…`。[跨库回归](../../contracts/verify_caption_handoff_cross_test.py)只读两包并用临时副本混合，不修改原包：

```powershell
& $py -B contracts/verify_caption_handoff_cross_test.py "$media" "$pkg_c" "$pkg_b" `
  --receipt-dir "$receipts" --receipt-handoff "$receipt_handoff" --font $env:FP_FONT
```

本次两包各自带 `--registration` 通过；12 个串用反例全部拒绝：整包或单文件交叉替换登记（`BASE_REGISTRATION`/`BASE_RECEIPT`）、交叉替换输出报告（`BASE_ARTIFACT`）、把另一包的媒体独立回执注入输出或经 `--receipts` 指定（`RECEIPT_jobId`）、同一包内把 `r2-receipt.json` 拷作 `r4-receipt.json`（r2/r4 成片同字节仍因 `RECEIPT_revision` 拒绝）、拷作 `r3-receipt.json`（`RECEIPT_revision`）、缺少一份独立回执（`MISSING_RECEIPTS`）。另用媒体组实际生成的独立回执目录与同源交接配对作为 donor 正例通过（`receipts=['r2','r3','r4']`）。脚本结束时核对原包全部文件摘要未变。底片字节相同无法靠摘要区分来源，必须由登记 ID、任务 ID、计划与独立回执绑定共同判定。

**格式核对与配合项。** 只读核对 backend `2e8173a` 的 `trial.py` 与 media-engine `3447d29` 的 `caption_trial.py`：单版请求 22 键、media `report.json` 顶层 11 键与每版 26 键均与校验器一致；用本机实际 backend 交接 JSON（`export-2580…`）和同源 media 实际输出目录跑通只读入口，得到 `306d16c910c8`、`a99fd2efcc3e`、`306d16c910c8` 三个成片摘要。main 提供的完整包 `fp-main-4eae506-c`/`-b` 同时含 `ordinary/`、`input/`、`output/`，两包均可带 `--registration` 通过；媒体组实际生成的独立回执目录也可作为 donor 通过（`receipts=['r2','r3','r4']`）。独立回执的生成与 `trial.py verify` 由 media-engine/backend 负责，架构只读入口同时接受媒体紧凑回执（11 字段加 `result`/`download`）和后端 `receipt` 提取的 26 键报告行两种形状，并分别核对实际成片与跨包替换。普通 `inputs` 输出目录自身不带登记回执，登记核对通过 `--registration` 指向同包 `ordinary/` 完成。

### 两种回执与登记证据的严格复验

后端 `8d195c9`（回执代码 `2db0f58`）与媒体 `52ef1c4` 在两套 E01 实物上联验，每包三版。每份紧凑回执有 13 键，含可选的 `download`。逐版用 `build_receipt` 在内存中计算的字段与磁盘回执一致。另将实际报告的 26 键行原样提取到临时目录，作为完整回执验证。两种格式均核对实际 MP4。每版 275 帧、528000 采样、62 字，最低逐字覆盖率 0.9821。

- 本入口针对后端合成试验，任务名为 `trial-{revision}-{sourceArtifactId}`。普通登记的 `bindings` 按剪辑顺序匹配渲染素材，按来源 ID 排序的 `current` 逐项核对同一素材、摘要、时长、权限和验证代次。渲染与验证结果必须匹配登记任务、代次、所用素材和底片摘要。
- 三行报告均检查字段集合。完整回执允许另带 `result`、`download`。报告和回执同时提供同一可选字段时，内容必须一致。重复 JSON 键、未知键、用布尔值冒充整数、错版下载和跨库串用均拒绝。
- 两包均含独立回执时，可省略上方跨库命令的 `--receipt-dir` 和 `--receipt-handoff`。脚本按底片登记 ID 选择另一包做串用测试。用 b、c 各自的原始交接、登记和输出复跑，4 个端到端正例通过，53 个反例被拒绝。两包全部文件前后摘要一致。

后端自带的 `test_trial_packages.py` 六例通过。另按实际 MP4 摘要核对两种回执共 12 次，逐项注入未知键、跨包来源、布尔序号与错误 ETag 共 48 次均被拒绝。两包各选三版，再向报告三行逐一加未知键，`select_receipt` 共 18 次均返回 `INVALID_REPORT`。

此检查能发现证据间的矛盾。离线包没有可信签名，无法证明一整套相互一致的伪造登记来自指定数据库。普通导出计划 ID 仅检查格式，源素材摘要仅核对登记内的一致性。复验不查询业务库，也不重新渲染或替换实物。

## 复跑

在 architecture 根目录执行 `python -B contracts/check.py` 和 `node contracts/check.mjs`。两端各接受 6 组正例并按预期拒绝 310 个反例，其中 [50 个新增反例](../../contracts/caption-trial-reject.json)覆盖错底片、换字体、重排换行、错帧、漏字、错版回执和下载等。静态校验只验证输入间的一致性。实测需另跑[离线脚本](../../contracts/verify_caption_trial.py)。

按[模拟字幕复跑环境](captions.md)准备 Python 3.10、FFmpeg/ffprobe 9.1、字体和媒体依赖。`$py` 指向该环境的解释器，`$env:FP_FONT` 为字体路径，`$evidence` 指向本地 E01 回放根目录，内含 `r2/project.json` 和 `r2/render/video.mp4`。在含媒体提交的共享仓库执行以下 PowerShell 命令。

```powershell
$work = Join-Path $env:TEMP ("fp-trial-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null
git archive --format=zip -o "$work/media.zip" 37eabea experiments/media-engine
Expand-Archive -LiteralPath "$work/media.zip" -DestinationPath "$work/source"
& $py -B contracts/verify_caption_trial.py "$work/source/experiments/media-engine" "$evidence"
```

脚本打印新的临时目录，内含三个独立编码文件、漏字故障文件及 `report.json`。固定样例会严格比对编码文件与字体摘要，不保证其他构建或设备逐字节复现。换环境时先排查输入和编码差异，不能据此认定用户素材有问题。本次只使用测试音和已知字形，未验证通用 OCR、真人转录或任意字体。默认烧录、断词处理和发布策略仍待协调。
