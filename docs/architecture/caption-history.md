# FP04 · 保存一次显示纠错，再撤销

本地隔离实验只处理 `synthetic-E01` 的一条模拟字幕。[样例](../../contracts/caption-history.json)复用 [E01 首秒剪辑](../../contracts/e01.json)、[模拟转录](../../contracts/captions.json)和[幂等规则](recovery.md)。r2 是不可改写的起点。保存追加 r3，紧接着撤销追加 r4。**r3、r4 可回查，均没有新成片。**

## 读取和提交

P 表示 `/api/v1/projects/synthetic-E01`。`GET P` 读取当前工程，`GET P/revisions/{id}` 回查固定快照。`POST P/edits` 的请求头 `Idempotency-Key` 取自 `edits[i].key`，请求体按 `body` 的名字读取 `save` 或 `undo`。只发送对应请求体。`head` 是另查工程的预期，`receipt` 是同文件内回执的名字，`history` 记录预期版本链。

| 版本 | 从何读取 | 显示内容和归属 |
|---|---|---|
| r1 | `e01.project` | 原始工程，未增加字幕字段 |
| r2 | `e01.editedProject` | 原快照不含 `caption`。模拟层用 `captions.references` 中 `id=pdf` 的原值“文牛” |
| r3 | `r3`，父版 r2 | `save` 与 `captions.correction` 相同。`groupId=mock-pdf`，顶层 `caption` 等于 `captions.corrected.reference`，显示“文件” |
| r4 | `r4`，父版 r3 | `undo` 仍用 `correctCaption`，`groupId=undo-mock-pdf`。服务端回查 r2 及其只读模拟词，复核 r3 后恢复原显示“文牛”。不回退版本指针 |

本次只允许片段实例 h、素材 h、字幕 pdf、转录 `mock-h` 及依次为 `check / format / file / open` 的四个完整词。源区间 [137000,1917000) µs，全部存活且无断词。命令只改 `displayText`，保留 `PDF` 两侧空格。`h-copy` 即使指向同一素材也不能套用纠错。禁止以客户端提交的任意文本替代历史原值。r3、r4 除版本号及单个 `caption` 外均与 r2 相同，片段、音轨、样式、原词“文牛”和词时不变。

`saveReceipt` 和 `undoReceipt` 沿用编辑回执。`clipMap` 保留全部实例的身份映射。`orphanIds=[]` 表示本次没有新增失锚，首秒删除后原有 `why`、`sent` 仍不可见。`invalidated.oldUs` 和 `newUs` 均为 `[[7137000,8917000]]`。`preview` 指向刚保存的版本，`pending` 不能用于判断已渲染、可下载或已开始排队。

## 八步回放

| 步骤 | 请求头键和请求体 | 结果 | 读回的 head |
|---|---|---|---|
| 1、2 | `save-pdf`，`save` 两次 | 两次 200，返回同一 `saveReceipt` | r3 |
| 3 | `save-pdf` 改发 `undo` | 409 `KEY_CONFLICT` | r3 |
| 4 | 另一标签用 `tab-b` 发 `save` | 409 `REVISION_CONFLICT`，`currentRevision=r3` | r3 |
| 5、6 | `undo-pdf`，`undo` 两次 | 两次 200，返回同一 `undoReceipt` | r4 |
| 7 | 重放第 1 步，模拟迟到重试 | 200，仍返回 r3 的 `saveReceipt` | r4 |
| 8 | 新键 `tab-c` 发旧 `undo` | 409 `REVISION_CONFLICT`，`currentRevision=r4` | r4 |

**服务端。** 校验访问范围和结构后，在同一工程的编辑事务中查历史键。同键同体返回原回执，合法异体冲突。新键再检查基线、实例、转录、完整词、素材引用、权限与验证代次，原子保存命令、快照和回执。独立操作另取键，不能用固定的 `groupId` 代替幂等键。当前基线下错绑、错词序或附带静音等修改应拒绝，不追加版本。

**前端。** 丢响应后按原键原体重试。回执只能证明那次操作成功，第 7 步不能将已知的 r4 覆盖为 r3。遇冲突保留本地意图并回查当前工程。主动查看 r3 可以显示纠正值，切回当前工程仍看 r4。

**媒体和评测。** `renders` 是离线显示对照，`revision` 选择字幕，`baseVideoRevision=r2` 选择无字幕底片。`mediaCase` 对照媒体实验的 `r2-regular / r2-corrected / r2-regular`。三次 pdf 均占 [179,223) 帧。`showOnHead` 按当前 r4 判断，即使 r2 与 r4 文字相同也不能复用旧版本标识。已叠字的对照样片不能再次叠字。`exports` 只向原 `POST P/jobs` 发送各自 `body` 并附独立键，r3、r4 均须返回 422 `INVALID_EXPORT`，不创建任务或用 r2 顶替。原 r1、r2 导出保持无字幕。

## 复跑与证据

1. architecture 根目录运行 `python -B contracts/check.py` 和 `node contracts/check.mjs`。两端各接受 5 组正例并按预期拒绝 260 个反例。其中 [62 个新增反例](../../contracts/caption-history-reject.json)以样例为根，额外的 `e01.` 和 `captions.` 路径指测试器深拷贝的两份输入，便于模拟片段切入一个微秒、换实例、原词被改写等情况。两端只做内存回放。
2. 对照 backend `0d54fa1` 的 `experiments/backend-import/E01.md` 中 FP04 一节。使用该组依赖、已有的本地 PostgreSQL 测试镜像和临时库，在 backend 根目录按下方命令复跑。指定环境变量才能包含共享样例用例。

```powershell
$env:FP_CAPTION_HISTORY = (Resolve-Path ../architecture/contracts/caption-history.json).Path
& $py -B -m pytest -q experiments/backend-import/test_caption_history.py
```

架构组用与该提交一致的临时副本独立运行，13 项通过，依赖报告一条 OpenTelemetry 弃用警告。另用 FastAPI TestClient 与空白临时 PostgreSQL 分别并发提交四次同键保存和撤销，每组仅新增一版。六次错实例、错转录或夹带静音均返回 422。回查四版与样例逐字段相同。核对后端组 HTTP 记录的八步结果、四版快照和两次导出拒绝，登记仅有 r1、r2。独立解码记录中的 r2 得到 528000 个采样，摘要与三次回读同一 r2 的记录一致。

媒体 `37eabea` 的 `compile_cues` 按 r4、r3、r2 倒序读取各版引用，完整计划均匹配[上轮媒体报告](captions.md)。前端 `c9b1181` 的 `captionPlan` 在 r2 本地开关纠错时与三组显示预期相符，该提交仍拒绝直接读取 r3、r4。此处未验证浏览器持久保存或新的字幕编码。断词补救、重新转录迁移、通用撤销和发布策略仍待协调。
