# E01 后端实际路由与浏览器 API 缺口

2026-12-17。按 backend `2e8173a` 的 [serve.py](../../experiments/backend-import/serve.py)、[service.py](../../experiments/backend-import/service.py)、[projects.py](../../experiments/backend-import/projects.py) 核对 frontend `9da4ac4:docs/frontend/api-audit.md`，补入 `3017c26` 的复用实测。本文记录实验行为和待定项，[浏览器 API](api.md) 仍是讨论稿。本轮只改离线工具。

## 注册表

在 `experiments/backend-import` 使用后端实验环境运行以下命令即可查看 15 个方法与路径组合，无需启动服务或连接数据库。

```powershell
& $py -B -c "import serve; print(*[(sorted(r.methods), r.path) for r in serve.app.routes if r.path.startswith('/api/')], sep=chr(10))"
```

`P` 固定为 `/api/v1/projects/synthetic-E01`，`Q` 为 `/api/v1/projects/{project}`，`U = Q/uploads/{upload}`，`J = Q/jobs/{job}`。9 条固定路径，6 条参数路径。参数路径仍受项目、会话与数据归属约束。实验服务监听回环地址，除健康检查外要求临时 Bearer。另有管理用 `GET /health`、`POST /__stop`。`GET /e01-manifest` 属于前端 Vite 代理。

| 方法与路径 | 实际行为和恢复方式 | 处理函数 |
|---|---|---|
| POST P/uploads | 按 sourceId、整件摘要和大小校验十源。新建 201，按源复用 200，忽略 name 和请求键。未知源 422。 | serve.create_upload |
| GET P/uploads | items 提供逻辑源、会话、状态、任务、摘要及可选素材号，无分页。 | serve.uploads |
| GET U | 返回 uploadId、state、partSize、parts、jobId，ready 追加 assetId。 | service.snapshot |
| PUT U/parts/{n} | 1 起算，E01 每块最多 65536 字节。按块号和 X-Part-SHA256 重放，冲突或冻结 409，过大 413，非法块 422。 | service.put / store_part |
| POST U/complete | 必须有键，按会话和清单指纹复用首个任务，202 uploaded。缺块 409 带 missingParts，异体清单 409。 | service.complete |
| GET J | 导入返回 uploadState、stage、seq 等。export- 前缀分派到导出快照，成功带 artifactId 和 sha256。 | service.status / projects.export_snapshot |
| POST J/retry | 页面未接。须有键，仅当前失败探测 PROBE_UNAVAILABLE 可首建子任务，重复返回已建子任务 202。 | service.retry |
| GET Q/assets/{asset}/verification | 独立核验 verify、succeeded、usable 和 error。上传 ready 仍需此检查。 | service.verification |
| POST P/generate | 同步 B1 校验十源及六片段绑定，返回 r1，按固定版本去重，不消费请求键。B1 拒绝时 422。 | projects.generate |
| GET P | 直接读最新完整快照，未生成返回 404 PROJECT_NOT_GENERATED。 | projects.head |
| GET P/revisions/{revision} | 固定快照，未知版本 404。 | projects.version |
| POST P/edits | 仅首秒剪辑、指定字幕纠错和追加撤销。原键同体重放，异体 409 KEY_CONFLICT，旧基线 409 REVISION_CONFLICT 带 currentRevision。preview.pending 仅为回执字段。 | projects.edit |
| POST P/jobs | 仅 export，基线 r1/r2。原键同体仍回 202 queued、seq=1 和原编号，进度须 GET J。异体 409，r3/r4 或缺键 422 INVALID_EXPORT。 | projects.export |
| POST P/jobs/{job}/cancel | 无需键，按任务号仅更新 queued/running，200 返回当前快照。登记先完成则保留成功，未知号 404。 | projects.cancel_export |
| GET P/artifacts/{job} | 只读已成功登记的文件，重验授权和摘要。200 或单段 bytes=start-end 的 206，支持省略 end，错误范围 416。返回 X-Revision、带引号 ETag。 | projects.read |

## 对照讨论稿的接入顺序

| 草案项 | 当前缺口和建议验收 |
|---|---|
| 1–2 会话与工程 | 缺登录、登出、CSRF、创建、列表、改名归档。先约定详情与 head 快照的关系，支持空工程，移除前端固定版本表和字母素材映射。用两个工程和切换账号验证隔离。 |
| 3–4 上传 | **3017c26 的两次隔离实测均保留 uploadId**。合成 a.mov 重选复用同一任务和素材，全程 4 次 PUT、1 次 complete。仅返回 ready 与 assetId、缺 uploadId 是草案允许的假设分支。建议保留可查询的会话号，或先让页面支持直接验证。还缺 role、分页、放弃、过期恢复和按 missingParts 补块。 |
| 5–7 素材 | 补列独立 verification。缺素材列表、代理媒体、授权区间搜索、关联与解除、引用影响、撤权及清理。验收 ready 但验证失败、撤权后继续下载、引用变化后旧确认三种拒绝。 |
| 8–9 版本与预览 | 缺历史列表、通用命令、写入结果查询、恢复、预览和候选。双页冲突后按权威 head 同步，迟到响应不得覆盖新版本。字幕试看片沿用[离线回执](../../experiments/backend-import/TRIAL.md)，不登记正式成片。 |
| 10–11 任务 | 需定稿生成是否推进 head、输入授权和输出结构。缺列表、事件、resume 和通用 retry。统一取消是否带键，区分失败重试与主动再导出。丢 202 后先查或同键重放，明确拒绝与网络未知应分开提示。 |
| 12 文件 | 缺成片列表、通用元数据和正式字幕策略。保留终态可信摘要或补元数据查询，事件仅给 artifactId 时先查快照。错版、摘要不符、授权失效均禁止装入。 |
| 13–14 授权与偏好 | 缺 consents、usage、feedback、preferences、memory。付费前需明确范围、期限和预算。关闭学习后切换视图不写反馈。 |

前端 W/X 日志只覆盖部分请求，不能据此统计全部路由调用次数。表内 retry 仅有后端实现，根页模拟没有调用它。生成与独立验证已存在于实验服务，草案首表仍需补列。以上建议均未新增 HTTP 能力。
