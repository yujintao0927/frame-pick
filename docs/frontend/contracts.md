# 联调清单 · M1 优先

沿用 [07](../07-backend.md) 的 /api/v1，P 为 /projects/{projectId}。对照 2026-12-17 backend 工作区 docs/backend/api.md 与 architecture 工作区 docs/architecture/contract.md。下述均为讨论中的消费约定。上传完成采用 main 协调的异步方案。隔离 E01 已实连的子集、仅本地能力及未落地项见[实际 API 核对](api-audit.md)。

## 上传、探测与重连 · FP01/12

| 收到什么 | 界面与允许操作 |
|---|---|
| POST P/uploads → 201 open，GET 会话返回 partSize、parts 与摘要 | 逐块 PUT，断开后 GET 缺块。未传完关页需重选文件并核对摘要，410 新建会话。同权复用 200 ready + assetId 可跳过分块 |
| POST P/uploads/{id}/complete → 202，例 {"uploadId":"u1","state":"uploaded","jobId":"j1"} | 显示已上传完，合并中，可离页查任务。相同键重放原回执。不能作为可剪素材 |
| running + stage=probe + uploadState=probing | 探测中，当前文件不加入生成请求。合并校验失败 integrity_failed 需重选并新建会话 |
| failed + probe_failed + error | INVALID_MEDIA 不重试，替换文件新建会话或排除。PROBE_UNAVAILABLE 在服务端退避耗尽且 retryable=true 后提供“重试探测” |
| POST P/jobs/{id}/retry → 202 + 新 jobId | 使用已校验原件，从 probe 继续。切换到子任务，重置序号，保留父任务失败记录。不得重新 complete 或上传 |
| succeeded + probe + ready + assetId | 仅可引用。单独跟踪代理状态，代理失败不回退探测。缺 assetId 时重新查会话，不猜 ID |

### 完整验证与导出

按 backend 91d9808 与 architecture 92f54d0，GET P/assets/{assetId}/verification 独立于导入。ready 只证明探测通过，截半视频仍可能读出首帧。已探测复用也要单查。canUse 只判断能否取得素材引用，canProcess 判断当前引用的完整解码结果，canExport 对固定版本的全部实际引用逐一检查。验证缺失、pending、running 或 failed 均禁止完整处理。只接受当前工程中匹配 assetId、stage=verify、state=succeeded、usable 严格为 true、没有 error 字段的结果。服务端仍需复核权限、用途、版本与验证状态，前端按钮不构成授权。

切换原件清空旧验证结果，单独以本地请求序号和素材编号过滤晚到回执。DECODE_FAILED 保留历史 ready，隔离失败原件，提示更换，保留此前有效成片。样例没有时长或帧数进度，界面只展示阶段和通过段数。模拟通过不证明真实导出、完整帧数或采样数正确。

文件会话用 state，任务快照和 SSE 用 jobId、uploadId、seq、state、stage、uploadState，成功时有 assetId，失败时 error 含 code、message、retryable、requestId。恢复先 GET P/uploads 与 P/jobs，按会话绑定的最新任务查 GET P/jobs/{id}。批量轮询，单项展开订阅 /events。先校验工程、上传与任务 ID，再去重 seq。跳号或事件失效查快照，断流退避轮询，刷新不再 POST。

## 按责任方交付

| 提供方 | 前端消费内容 | 联调验收 |
|---|---|---|
| 后端 · 工程与权限 | POST/GET /projects，工程详情需 headRevision、可执行动作、归属、用量和授权摘要。登录失效可恢复。外发前需范围、提供方、预算及拒绝后的动作 | 跨账号不可见，403 不发起外调，预算不足不重试扣费，T11 |
| 后端 · 任务 | POST P/jobs 带 kind、baseRevision、assetIds、options；快照另需 done、total 可空、unit、warnings、输入请求、候选或 artifactId。cancel、resume(inputRef)、retry 分开 | 等待输入后续跑，取消中不提前报终态，重复键同结果，T12 |
| 后端 · 保存 | GET P/revisions 与指定快照；POST P/edits 带 Idempotency-Key 与 baseRevision、groupId、commands。回 revision、parentId、groupId、clipMap、orphanIds、invalidated.oldUs/newUs、preview | r1 → r2，刷新仍可追溯，旧成功回执不倒退 head，T06/07 |
| 后端与 AI · 删改及候选 | GET P/candidates/{id} 需基线、来源片段与词、未采用区间、相邻词、证据、备选互斥组、风险、锁定冲突、前后影响范围、试听引用。应用统一走 edits | E01 恢复补充不重复第二步，E03 事实冲突暂停，T02/03 |
| 媒体 · 索引 | 探测流 timeBase、firstPts、origin、旋转、SAR、色彩、音频起点与采样率。代理映射、关键帧、缺帧索引、分级波形、缩略图按源区间分块。转录需 transcriptRef、词 ID、源时间、原文与置信 | VFR、非零音频起点、横竖混拍、空轨。更正 displayText 不污染原文，T04 |
| 媒体与后端 · 预览 | GET P/revisions/{id}/preview?profile=… → pending + jobId、failed + 原因、ready + 清单。含 revision、profile、画布、图层、裁切、字体版本、混音、代理时间映射、失效范围、精看引用。GET P/assets/{id}/media 支持鉴权单 Range | seek 返回 206，越界 416 重新取元数据。精看失效显示旧版标识，不能冒充新版，T06/08 |
| 后端与媒体 · 导出 | export 任务绑定固定 revision、profileRef、素材与渲染依赖。GET P/artifacts/{id} 含 X-Revision、ETag、Range | 导出期间改稿，旧文件版本不变，失败保留旧成果，T08 |
| 后端 · 素材及学习 | GET P/assets、GET /assets 按 q、purpose 查片段；引用检查与撤权。P/feedback 需来源版本、作用域、撤销关联；/preferences 支持查看、更正、暂停与删除 | 撤权后不可用，删除记忆后不重建，T09/10 |

## 命令状态与尚缺字段

浏览器从草稿到待确认再到已保存。超时为结果未知，原键原内容重询。只在 retryable 时按 Retry-After 重试。401 恢复认证，409 区分缺块、键冲突与版本冲突，版本冲突用 currentRevision、conflictIds 展示差异。422 锁冲突定位对象，413 提示限制，429 区分并发和预算，503 保留本地意图。服务端按组全成或全败。

优先请共同定稿局部恢复的相邻锚点参数、候选试听和转录读取方式、预览清单样例、锁冲突字段、用量授权查询。全版 restore(scope=whole) 与恢复一句需清楚区分。未达成一致前用本地样例，浏览器不得传文件系统路径、任意命令或自行抬高费用上限。
