# 后端接口与数据契约

[文档首页](../README.md) · 草案 v0.1 · 用于前后端讨论，尚无运行中的 API

## 数据边界

| 实体 | 最小字段及约束 |
|---|---|
| Project | id、ownerId、title、headRevision、createdAt。拥有者来自认证上下文 |
| Asset / Rendition | id、ownerId、摘要、媒体探测、来源与授权、存储引用。代理记录原件 ID 和变换参数 |
| ProjectAsset | projectId、assetId、用途、状态。共享个人库存仍须满足归属与使用范围 |
| Transcript | assetId、版本、语言、模型版本、词或句 ID、源区间、原文、置信信息。字幕修订独立保存 |
| Revision | id、projectId、parentId、schemaVersion、工程快照、命令、生成依据。保存后不可原地修改 |
| Job / Artifact | id、类型、基线版本、阶段、状态、幂等键、尝试次数、租约、输出引用、错误、成本 |
| Preference / Feedback | ownerId、上下文、来源版本、行为、置信依据、是否显式、失效状态 |
| Consent / Usage | 授权范围、用途、有效期、提供方、预留和实际用量。执行前重新校验 |

## 最小接口建议

路径相对 /api/v1。下表 P 代表 /projects/{projectId}。所有资源按当前身份校验，不接受浏览器指定的服务器路径、任意命令或费用上限提升。

| 方法与路径 | 输入 | 返回与约束 |
|---|---|---|
| POST /projects，GET /projects | title，分页游标 | 新工程与初始版本，或本人列表 |
| POST P/uploads，PUT P/uploads/{id}/parts/{n} | 文件元数据，分块字节与摘要 | 上传 ID、已收分块与校验结果 |
| GET P/uploads/{id}，POST P/uploads/{id}/complete | 完整摘要与分块清单 | 断点信息或 assetId，缺块不得完成 |
| GET P/assets，GET P/assets/{id}/media | 筛选、代理类型、字节范围 | 仅返回授权元数据或可播放内容 |
| POST P/jobs | kind、baseRevision、assetIds、options | 202 和 jobId。分析、生成、局部重做、检查、导出共用 |
| GET P/jobs/{id}，POST P/jobs/{id}/cancel | 任务 ID | 阶段、已完成数、总数或未知、警告、候选版本或文件 |
| GET P/revisions/{id}，GET P/revisions | 版本或游标 | 快照或历史，支持重开工程 |
| POST P/edits | baseRevision、groupId、commands | 原子保存并返回新版本。应用 AI 候选、恢复历史也走命令 |
| GET P/artifacts/{id} | 导出 ID | 鉴权后下载，包含实际渲染版本 |
| GET /preferences，PATCH /preferences/{id}，DELETE /preferences/{id} | 上下文或明确修改 | 查看、更正、删除及使衍生缓存失效 |
| POST P/feedback | revisionId、目标、反馈类型、可选原因 | 只在允许学习的范围内进入偏好流程 |

### 工程片段示例

```json
{
  "schemaVersion": 1,
  "projectId": "demo",
  "revision": "r1",
  "timeUnit": "us",
  "clips": [
    {"id":"a","assetId":"A","inUs":2000000,"outUs":7000000,"startUs":0},
    {"id":"b","assetId":"B","inUs":1000000,"outUs":5000000,"startUs":5000000}
  ],
  "overlays": [
    {"id":"note","anchor":{"clipId":"b","sourceUs":2000000},"durationUs":1000000,"kind":"text","text":"示例","locked":false}
  ]
}
```

### 编辑请求示例

```json
{
  "baseRevision":"r1",
  "groupId":"edit-01",
  "commands":[{"op":"rippleDelete","clipId":"a","fromSourceUs":2000000,"toSourceUs":3000000}]
}
```

预期 r2 中 b 的 startUs 为 4000000，note 在 5000000 出现。校验器拒绝越界、负时长、无来源素材、非允许命令、非法轨道冲突和锁定破坏。写入命令、快照和推进 head 在同一事务中完成。

## 任务状态与错误

queued → running → succeeded；running 可进入 waiting_input、failed 或 cancelling；waiting_input 补足输入后回到 queued；取消后为 cancelled。重试保留父任务与已验证产物。阶段和任务状态分开，例如 running + transcribe。结果生成后若 head 已变化，保留为候选，不抢占当前版本。

- 创建任务和提交编辑使用 Idempotency-Key，按用户、工程、操作和请求摘要去重。同键同内容返回已有结果，不同内容返回 409。先查幂等记录再校验版本。
- 工作者持短期租约和心跳；超时回收，过期执行者不能写回。外部请求结果不明时先对账，避免盲目重试计费。
- 401 未认证；403 未授权动作；404 不可见资源；409 版本或幂等冲突；413 超限；422 区间、权限配置或媒体不合法；429 并发或预算限制；503 依赖暂不可用。错误返回 code、可读说明、retryable、requestId，不回传密钥或内部路径。
- 数据结构演进保留旧快照和版本读取测试；迁移先复制验证、保留回滚路径。删除原片前展示引用范围，按用户决定处理受影响版本与缓存。
