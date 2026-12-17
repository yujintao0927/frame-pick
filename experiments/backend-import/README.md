# M1 异步导入隔离实验

对应 [FP01、FP12](../../docs/02-product.md)、[导入回执](../../docs/backend/api.md) 和 T01、T08、T12 的部分故障场景。仅用于合成输入。禁止把此服务接到真实账号、素材或数据库。

## 复跑

从 backend 仓库根目录执行。需要 Python 3.10、Docker Linux 容器及本机已有 postgres:16-alpine 镜像。依赖准备与实验分开。下例使用 PowerShell，跨分支比对只读 architecture 工作区，已验证提交 afbf2e5。

```powershell
python -m venv experiments/backend-import/.venv
& experiments/backend-import/.venv/Scripts/python.exe -m pip install -r experiments/backend-import/requirements.txt
$env:FP_M1_CONTRACT = (Resolve-Path ../architecture/contracts/m1.json -ErrorAction Stop).Path
& experiments/backend-import/.venv/Scripts/python.exe -B -m pytest -q experiments/backend-import
```

也可把 FP_M1_CONTRACT 指向已集成的 contracts/m1.json。未设置时仅执行本地断言，不做跨分支比对。测试自动创建随机口令和随机回环端口的临时 PostgreSQL，使用 tmpfs，无宿主挂载，结束强制移除本次容器。测试不接受已有数据库，使用 FastAPI TestClient 发 ASGI 请求，子进程启动独立 Python worker，每次最多领取一个任务。FFmpeg 来自 imageio-ffmpeg，只从管道处理合成输入。测试无需外部业务服务。

## 服务端保证与观测点

- 会话与上传由夹具预置。服务端核对 Bearer 摘要、owner 与 project，客户端不能指定素材 ID 或调用完成写回。块大小 1024 字节，每个上传最多 1 MiB，仅为验证拆块。按上传行串行化写入，分片主键兜底。complete 验证有序清单，按上传唯一创建任务，重复键或不同键同清单均重放原 202，异体拒绝。
- PostgreSQL 保存原件、任务和历史回执。独立进程通过 SKIP LOCKED 领取，租期 45 秒，使用 epoch、当前任务、状态和期限保护写回。仅可信 worker 能登记资产，FFmpeg 无数据库连接参数。探测暂不可用仅重试三次以内，耗尽返回 PROBE_UNAVAILABLE。显式 retry 创建唯一子任务，原件摘要再验，旧任务不变。
- ready 表示上传完整且可读取首个视频帧，允许引用 assetId。后续单独运行 worker.py --verify-next 领取待验证素材。**只有验证成功才可用于要求完整解码的流程**。后续消费者须在服务端核验，客户端显示不能代替权限检查。本实验未实现下游导出。
- 提议新增 GET /api/v1/projects/{project}/assets/{asset}/verification。状态 pending → running → succeeded 或 failed。与导入任务分开保存，不回写历史 ready；失败隔离该素材，停止依赖它的处理，提示替换，保留此前有效成片。以下为实验回执，尚未写入共享契约。

```json
{"assetId":"A","stage":"verify","state":"failed","usable":false,"error":{"code":"DECODE_FAILED","message":"完整解码失败，请替换原件。","retryable":false,"requestId":"req4"}}
```

## 复核清单

| 用例 | 通过条件 |
|---|---|
| 分片和 complete 竞争 | 乱序、缺块、错摘要、同号异体可辨；四个并发 PUT、四个 complete、两个 worker 只产生一个任务和一个素材 |
| 坏片和摘要不符（两个用例） | INVALID_MEDIA 与 INTEGRITY 分离，无 assetId，拒绝重试 |
| 探测故障 | 注入解码器不可用，耗尽后删除测试分片，显式重试仍能成功；重复 retry 同一子任务 |
| 过期回收 | 已进入 probing，强制过期，旧执行者在回收前后均不能写回 |
| 访问控制 | 未认证 401，异主或跨工程 404，越权 PUT、complete 不改变状态 |
| 完整与截半 MP4（两个用例） | 同一两秒 MPEG-4/AAC faststart 输入按字节截半并重算上传摘要。分别验证音视频首帧，再检查严格全解码结果，原导入快照不可变 |

跨端比较 complete、invalid、ready、unavailable、retry、latest、recovered 的字段及固定值。ID 和 seq 随运行生成，检查类型、关联和前进关系。未验证 SSE 晚到事件。Windows、PostgreSQL 16.16、FFmpeg 9.0.2。FastAPI 导入时产生 OpenTelemetry 弃用警告。

范围限制：本实验用 bytea 保存小样本，未验证真实大文件吞吐、文件系统断电、浏览器、生产认证、取消和常驻心跳。只验证所列格式的严格解码退出状态，完整性仍需媒体组对照计划核验逐帧 PTS、帧数与去填充采样数。某些边界截断可能正常退出，不能据此推断源文件与拍摄原件一致。
