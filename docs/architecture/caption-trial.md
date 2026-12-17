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
