# 浏览器 API 讨论稿

[E01 实际路由、前端调用与待定差异](e01-api-audit.md)

[返回评审](README.md) · 扩展 [07](../07-backend.md)，以 architecture A1 讨论稿对齐编辑语义。前缀 `/api/v1`，P = `/projects/{projectId}`。示例省略会话、CSRF 和追踪头。除登录外均认证。创建工程、上传会话、完成上传、编辑、任务及动作、授权和反馈携带稳定 Idempotency-Key，分片用上传 ID、序号和摘要。列表以 cursor、limit 请求，返回 items、nextCursor。时间戳 UTC，ID 为不透明字符串。

| 方法与路径 | 输入 → 成功结果 |
|---|---|
| POST /session，GET /session，DELETE /session | login、password → 设置 Cookie；读取本人和 CSRF 令牌；登出撤销 204 |
| POST /projects，GET /projects，GET P，PATCH P | title → 201 含 id、headRevision；本人分页；详情；改名或归档，保留历史 |
| POST P/uploads，GET P/uploads，GET P/uploads/{id} | name、bytes、sha256、role → 会话或同权复用；本工程会话含最近终态；已收块、摘要和最新任务 |
| PUT P/uploads/{id}/parts/{n}，POST P/uploads/{id}/complete，DELETE P/uploads/{id} | 二进制及 X-Part-SHA256 → 200 分片回执；清单 → 202 含 jobId，完成后查 assetId；放弃未完成上传 204 |
| GET P/assets，GET P/assets/{id}/media | role、state → 来源、许可与探测状态；kind、单 Range → 200/206，越界 416 |
| GET /assets，POST P/assets，DELETE P/assets/{id} | q、purpose → 本人获准片段及源区间；assetId、role → 关联；解除关联前检查引用 |
| GET /assets/{id}/references，POST /assets/{id}/revoke，DELETE /assets/{id} | 查询影响；撤权立即禁用；带确认的影响摘要申请清理，引用变化 409 |
| GET P/revisions，GET P/revisions/{id}，POST P/edits | 历史；固定快照；命令组 → 新版本回执，含恢复与候选应用 |
| GET P/revisions/{id}/preview?profile=…，GET P/candidates/{id} | pending + jobId、ready + 计划清单或 failed + 原因；候选基线、差异、疑点 |
| POST P/jobs，GET P/jobs，GET P/jobs/{id}，GET P/jobs/{id}/events | kind、baseRevision、assetIds、options → 202；按状态分页；快照；SSE |
| POST P/jobs/{id}/cancel、/resume、/retry（同一任务前缀） | 取消意图；补 inputRef 后重新排队；失败后新建子任务并返回 jobId |
| GET P/artifacts，GET P/artifacts/{id} | 按 revision 查文件、摘要和状态；鉴权下载含 X-Revision、ETag，支持 Range |
| GET/POST P/consents，DELETE P/consents/{id}，GET P/usage | 查授权、确认服务端提议的范围和期限、撤销；按任务查预留、实付、待对账与单位 |
| POST P/feedback，GET /preferences，PATCH/DELETE /preferences/{id}，PATCH /memory | revisionId、target、action → 反馈；查看、更正、删除；learnEnabled 与 useMemory 分别控制 |

## 示例一 · 单文件断点

以下是传输层测试向量，字节为 ASCII abc，非可解码媒体，探测应隔离。POST /projects/demo/uploads 携带键 upload-01。

```json
{"name":"take.mp4","bytes":3,"role":"source","sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"}
```

201 回执。对已探测且可复用的输入可直接 200 返回 state=ready、assetId，略过分片。

```json
{"uploadId":"u1","state":"open","partSize":8388608,"parts":[]}
```

PUT P/uploads/u1/parts/1，Content-Type 为 application/octet-stream，X-Part-SHA256 为上述摘要，正文为三个字节。响应丢失后 GET P/uploads/u1 返回 200。

```json
{"uploadId":"u1","state":"open","partSize":8388608,"parts":[{"n":1,"bytes":3,"sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"}]}
```

POST P/uploads/u1/complete 的请求与 202 回执如下。所有块到齐仅表示上传完，后台还需合并、校验和探测。

```json
{"sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad","parts":[{"n":1,"sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"}]}
```
```json
{"uploadId":"u1","state":"uploaded","jobId":"j1"}
```

### M1 导入结果

upload.state 依次为 open → uploaded（分片齐全，任务 queued 或 running + assemble）→ probing（原件校验通过，正在探测）→ ready 或 probe_failed。合并摘要不符单列 integrity_failed。仅 ready 暴露可用 assetId。GET 上传会话返回最新 jobId，任务快照与 SSE 共用 state 表示任务状态，uploadState 表示文件状态。两者同事务更新。重开页面按工程列会话并查任务，未传完文件重选校验后补缺块。

上例坏输入的终态与另一个合法样片的成功终态如下。

```json
{"jobId":"j1","uploadId":"u1","seq":4,"state":"failed","stage":"probe","uploadState":"probe_failed","error":{"code":"INVALID_MEDIA","message":"无法解码，请替换文件。","retryable":false,"requestId":"req1"}}
```
```json
{"jobId":"j9","uploadId":"u9","seq":5,"state":"succeeded","stage":"probe","uploadState":"ready","assetId":"A"}
```

complete 重放返回原 202，不创建第二个任务。探测进程暂不可用时自动退避，耗尽后报 PROBE_UNAVAILABLE、retryable=true。POST P/jobs/{id}/retry 返回 202 和新 jobId，会话切到新任务，复用已校验原件，从 probe 继续。旧任务保留失败快照，客户端先匹配最新 jobId 再比 seq。损坏或整件摘要错误需重新选择正确文件并创建会话。代理由后续任务生成，代理失败不撤销已通过的探测。

## 示例二 · 保存与冲突

对 07 的 demo 发送 POST P/edits，键 edit-01。请求、200 回执和另一标签页以新键基于 r1 提交的 409 分别如下。

```json
{"baseRevision":"r1","groupId":"edit-01","commands":[{"op":"rippleDelete","clipId":"a","fromSourceUs":2000000,"toSourceUs":3000000}]}
```
```json
{"projectId":"demo","revision":"r2","parentId":"r1","groupId":"edit-01","clipMap":{"a":["a"],"b":["b"]},"orphanIds":[],"invalidated":{"oldUs":[[0,9000000]],"newUs":[[0,8000000]]},"preview":{"revision":"r2","state":"pending"}}
```
```json
{"code":"REVISION_CONFLICT","message":"工程已有新版本，请核对本地修改。","retryable":false,"requestId":"req3","currentRevision":"r2","conflictIds":["a"]}
```

保存后 b 从 4 秒开始，note 在 5 秒出现。失锚对象保留来源并提示处理。历史恢复命令建议用 op=restore、revision=r1、scope=whole，基线 r2；候选应用建议 op=applyCandidate、candidateId，命令参数待统一。

## 示例三 · 固定版本导出

POST P/jobs，键 export-02。请求、202 和 GET P/jobs/j2 的快照如下。

```json
{"kind":"export","baseRevision":"r2","assetIds":["A","B"],"options":{"profileRef":"wide-v1"}}
```
```json
{"jobId":"j2","state":"queued","seq":1}
```
```json
{"jobId":"j2","baseRevision":"r2","state":"running","stage":"render","done":32,"total":null,"unit":"frames","seq":7,"warnings":[]}
```

events 返回 text/event-stream，每条以空行结束，示例为最后一条。

```text
id: 8
event: job
data: {"jobId":"j2","baseRevision":"r2","state":"succeeded","stage":"verify","seq":8,"artifactId":"out2","warnings":[]}

```

同源 Cookie 认证，禁代理缓冲，注释心跳，终态关闭。按 [SSE 规范](https://html.spec.whatwg.org/multipage/server-sent-events.html) 用 Last-Event-ID 补发；首次订阅给当前快照，事件过期、跳号或刷新时读 GET，按 jobId 去重并忽略旧 seq。批量页面轮询列表，仅展开的任务订阅，失败退回带退避轮询。重连不创建任务。

错误均含 code、message、retryable、requestId。401 重新登录，403 动作无权，404 不可见，409 键冲突、缺块或版本变化，410 已过期会话，413 超限，422 摘要错误、非法媒体或 LOCK_CONFLICT，429 并发或预算，503 暂不可用。仅对可重试错误沿用原键并尊重 Retry-After。预算不足需降级或等待，不能自动加额。
