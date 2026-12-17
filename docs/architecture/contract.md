# 工程与调用契约草案 A1

**M1 增量**　以 [contracts](../../contracts/README.md) 的样例为准。导入采用 backend 256e282 的异步流程，覆盖 07 的同步完成示意。complete 返回 202 和 jobId，任务探测成功且 uploadState=ready 才暴露 assetId。首次创建时已验证且同权可复用的素材可直接返回 ready。其余草案未整体冻结。

[总览](README.md) · FP01–09、11–12 · 在 [07 的两个 JSON](../07-backend.md) 上增量讨论。A1 是讨论稿编号，现有示例仍为 schemaVersion 1。以下字段还没有线上兼容承诺。

## 唯一可写路径

工程是不可变 Revision 的集合，head 指向当前版本。快照保存编辑决定，原件、转录和代理各自有版本。时间轴直接投影快照，文稿按播放顺序连接片段覆盖的词，对话先生成候选。三者都提交同一种命令组。任何一条不合法则整组失败。AI、播放器和媒体进程均无权写 head。

| 对象 | 建议字段与校验 |
|---|---|
| Revision | 沿用 projectId、revision、schemaVersion、timeUnit、clips、overlays。补 parentId、tracks、captions、profileRef、locks、transcriptRefs。服务端记录作者、命令组、候选及来源摘要。时间和 ID 不由文件名推断 |
| Asset / Stream | assetId、digest、probeVersion、durationUs、origin、streams。每流有 streamId、type、timeBase={num,den}、firstPts、indexRef。探测含旋转、SAR、色彩、音频采样率、声道和编码延迟。大索引单存，PTS 超安全整数用十进制字符串 |
| Track / Clip | track={id,kind,z,muted}。clip={id,trackId,assetId,inUs,outUs,startUs,linkId}。M1 主轨单片段默认带同期声，分离的人声用相同 linkId 联动，避免重复混音。主轨连续无重叠，空白需显式表达。独立音轨可混，画面按 z、轨道 ID、对象 ID 依次绘制 |
| Transcript / Caption | transcriptRef 固定原片、转录版本、词 ID、源区间、文本和置信。字幕保存 clipId、transcriptRef、wordIds、displayText、styleRef，纠错只改显示。重复引用同源时以片段实例区分。重转录需显式对齐，不能复用旧词号猜测 |
| Overlay | 继承 07 的 id、kind、durationUs、locked。anchor 为 {clipId,sourceUs}、{clipId,transcriptRef,wordId} 或 {projectUs} 三选一。图片另带 assetId 与授权引用。box 为旋转和像素比例校正后、目标画布左上原点的归一化 x/y/w/h。样式、裁切按画幅存覆盖值。关键帧用相对对象起点的 offsetUs 和插值类型，首轮只做静态 |
| Profile | 固定宽高、fps 分子分母、sampleRate、色彩转换、字体文件摘要、布局及引擎版本。横竖版共用剪辑决定，各自编译。不得从浏览器窗口推导导出尺寸 |

旧 07 样例读入时隐含一条主轨、同期声随片、无字幕，示例缺失的探测和 profile 在渲染前补齐或报缺失。写入前拒绝未知操作、重复 ID、悬空素材、非法层级、非有限值或非法区间。未知主版本只读提示，迁移复制生成新版本，保留旧读器和样例。

## 时间与切点

- 编辑时间为非负安全整数微秒，所有区间左闭右开，满足 `0 ≤ inUs < outUs ≤ durationUs`。中间乘法用任意精度整数。M1 只接受 1 倍速。`projectUs = startUs + sourceUs - inUs`。变速以后增加有理数并同步锚点、音频和反向寻址，当前拒绝。
- 应用容器 edit list 后以所选流最早有效展示事件为有理数原点，保留各流偏移、音频 priming 与尾填充和负的解码预滚。源时间为 `pts × timeBase − origin`，均按秒的有理数计算。不要分别将首音、首帧归零。代理索引记录原件摘要、旋转与缩放、代理区间到源 PTS 的映射、误差范围和缺帧，不能从平均帧率反推。近似代理不参与精确选帧。
- **候选切点规则**采用帧起始时间归属。边界 t 转到滤镜输入时间基取 `ceil((origin + t/1000000) / timeBase)`，前提是滤镜输入仍用原时间轴，否则先转换原点和时间基。取实际 PTS 在两界之间的帧。相邻段共用边界。VFR 通过索引查找，从前一关键帧解码。无帧的短区间提示调整，不偷用删除侧画面。切点落在帧间时是否改用覆盖该时刻的帧，交媒体组对比。
- 编译时输出第一个属于边界之后的帧号为 `ceil(projectUs × fps.num / (1000000 × fps.den))`，音频同理按采样率换算。按绝对边界相减，避免逐段舍入累计漂移。按共同时间轴补缺失音频为静音，记录补齐范围。视频帧间保持、首帧等待策略需写入计划，禁止隐式拉伸。导出检查编码器填充和实际解码起点。

## 命令与响应

沿用 [07](../07-backend.md) 的 /api/v1、错误码和上传、任务、历史、下载接口。P 表示 /projects/{projectId}。`POST P/edits` 带 Idempotency-Key，body 为 baseRevision、groupId、commands。示例仍用 07 的 edit-01。建议成功回执如下，时间对均为工程区间。

```json
{
  "projectId":"demo","revision":"r2","parentId":"r1","groupId":"edit-01",
  "clipMap":{"a":["a"],"b":["b"]},"orphanIds":[],
  "invalidated":{"oldUs":[[0,9000000]],"newUs":[[0,8000000]]},
  "preview":{"revision":"r2","state":"pending"}
}
```

1. 鉴权和资源可见性检查后，按身份、工程、操作、键查重，比较规范化请求摘要。相同则重放原回执，异体 409。再锁工程行校验 head、授权、锁与依赖。并发同键靠唯一约束串行化。事务内写新快照、命令、必要任务、幂等回执和条件推进 head。重放旧成功不代表当前 head 仍在该版本。
2. `split(clipId,sourceUs)` 只允许内部切点，产生两个新 ID，clipMap 按播放顺序返回。`rippleDelete(clipId,fromSourceUs,toSourceUs)` 删首尾可保留 ID，删中间返回两段，全删返回空数组。整体前移后续主轨与同期声。固定工程锚点不移动，超尾标待处理。源锚点按存活区间重绑，恰在分割点归右。跨边界对象按保留范围裁分，失去锚点保留原引用并列入 orphanIds，未解决前阻止无提示导出。
3. 文稿删除先从词映射到具体 clip 和源区间，跨片段按后向前生成一组命令。词跨切点时按起点唯一归属并提示断词。`correctCaption` 仅改字，`replaceVisual` 默认保留声音，`setOverlay` 修改图层，`lock` 保护对象与依赖。移动或重排显式指定目标片段前后，联动后重新校验。波纹位移触及锁也返回 422 LOCK_CONFLICT 和对象 ID，不自动解锁。
4. `restore` 引用历史 revision 和范围，局部恢复另给相邻存活 ID 或人工插入点。回读历史来源、复核权限和依赖，生成以当前 head 为父的新版本。撤销组同理。409 返回 currentRevision 和冲突对象，保留本地草稿，禁止客户端自动覆盖。
5. 文稿选中 A 的 [2s,3s)、时间轴删除工程 [0s,1s)、对话提议删除首秒，经定位和授权均应生成 07 的命令。比较语义快照而非版本 ID。r2 的 b 从 4s 开始，note 为 [5s,6s)，固定 6s 标记仍在 6s。撤销为 r3，内容等价 r1。

## 派生接口（建议新增）

| 边界 | 输入 → 输出 |
|---|---|
| AI → 校验器 | planId、baseRevision、evidenceRefs、actions、reason、alternatives、review、fallback、runId → 白名单命令候选、受影响 ID、前后区间和疑点。沿用 [08 的 addOverlay](../08-ai.md) 映射成 setOverlay。初版由校验器将有序证据 ID 解析为 assetId + 源区间再申请构建主轨，服务端分配片段 ID。自动模式也按授权走同一事务 |
| API → worker | jobId、attempt、epoch、固定 revision、输入引用及摘要、profileRef、stage、限制 → 进度、带摘要的尝试产物、警告或错误码。仅可信调度层解析存储引用，子进程不接收数据库凭据 |
| 编译器 → 两端 | planId、revision、profile、engineVersion、按层绘制指令、音频混合包络、源 PTS 和输出帧/样本边界、排版字形或透明图层引用、依赖摘要。计划可重建，不接受客户端上传渲染脚本 |
| GET P/revisions/{id}/preview?profile=… | pending + jobId、failed + 原因或 ready + 计划清单。含代理映射、音频偏移、图层与字体版本、失效区间。媒体走鉴权 Range，响应晚到按 revision、profile 和本地请求序号丢弃。保存成功与精看就绪分开 |
| GET P/jobs/{id} | 权威状态快照带递增 seq，允许 SSE 推送相同字段。断线用快照恢复，旧 seq 忽略。候选过期仅展示差异，固定版导出照常归档并标版本，禁止覆盖新版本 |

## 候选与评测投影

服务端给候选封套绑定 schemaVersion、inputDigest、policyRevision、budgetRef 和基线。每条选段决策给出 disposition（keep、drop、review）与证据 ID。模型不能决定真实时间戳、授权和预算。证据缺时间时只可离线评分，不能执行。执行前重查策略代次、引用和锁，调用前无法预留硬上限则不自动付费。

公开选段结果 JSONL 每行必填 id、order、drop、review，后三者按输入片段 ID 互斥、完整覆盖。order 是保留顺序，review 是待确认项，分组关联另存。可选 metadata 和实际剪后原话映射 texts。不要把公开候选当作完整工程。评分侧另存 split、episodeGroup、labels/scorer/candidate 摘要、随机种子、失败与重试、源到工程映射、人工证据和撤回状态。生成侧不读取这些标签。

以上是最小互操作语义。待评审后再从单一 schema 生成类型与正反样本，HTTP 版本、工程版本、模型输出子集、渲染器版本分别演进。
