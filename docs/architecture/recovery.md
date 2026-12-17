# E01 编辑和导出断线恢复 · FP07 / FP12

以 [E01 首秒剪辑](e01.md)、backend 003ea98、frontend 7e201e8 为核对点。只用本地合成输入，原有导入、编辑和媒体协议不变。P 代表 `/api/v1/projects/synthetic-E01`。本轮覆盖一次编辑和一个固定版本导出，未实现通用离线编辑队列。

[正例时序](../../contracts/recovery.json) 与 [反例](../../contracts/recovery-reject.json) 是测试投影。key 代表 Idempotency-Key 请求头，status 是服务端结果，lost 表示已提交但调用端未收到响应。visible 是标签页最后确认的版本。索引、别名及客户端观察值均不发给 API。

## 从 r1 恢复到 r2

| 次序 | 实际请求 | 客户端与服务端的判定 |
|---|---|---|
| 1 | POST P/edits 使用 e01-cut 和 [e01.json](../../contracts/e01.json) 的 edit | 提交后丢弃 200。服务端已有 r2，客户端只确认到 r1，应显示结果未知。不能因网络异常断言未保存 |
| 2 | 原键、原体重发 | 200 重放同一份 receipt。先核对 parentId、groupId 和 revision，再读 GET P/revisions/r2。重开时 GET P 可读到最新工程，但仅看到 r2 无法证明指定请求成功 |
| 3 | 同键，正文换成 changed，只改 groupId | 409 KEY_CONFLICT。不能换新键自动再提交。结构非法的请求先拒绝，布尔值不得当作整数零 |
| 4 | 标签 B 基于旧 r1，以独立键 tab-b 提交 changed | 409 REVISION_CONFLICT，currentRevision 为 r2。保留本地意图，取最新快照后由用户决定如何继续。两标签默认点击同一按钮都会发送 e01-cut 和相同命令，因此走第 2 步，不能用来证明旧基线冲突 |
| 5 | POST P/jobs，export-r2，正文为 kind=export、baseRevision=r2 | 原 202 丢失。重放要取回相同 jobId，即使此时已在验收，202 仍是 queued、seq=1。GET P/jobs/{jobId} 才能取得最新状态。改为 r1 仍用相同键应为 409 KEY_CONFLICT |

**服务端事务**。按身份和工程校验可见性，先校验请求类型，锁版本并查同键记录，再判断基线和业务许可。编辑、版本与回执同事务。导出按固定版本冻结引用，重复请求只读原回执。执行和登记仍须复核授权、验证代次与任务租约。旧版有效任务可单独归档，不能覆盖当前工程。

## 三个独立刷新起点

refresh 只列任务相关调用，已先恢复当前身份、工程和版本。intent=0 指 exports 数组第 0 次明确请求的原键、原体和范围。以下为客户端应达到的恢复行为。

- 没有待恢复意图时不提交任务。仅凭工程存在就自动 POST 会产生额外工作。
- 有提交意图、没有 jobId 时，原样重发一次 POST，再按回执 ID 查询。不能从刷新后的 head 改写原始 baseRevision。
- 已知 jobId 时直接 GET，过期页面的响应不得覆盖当前视图。若本地不保留意图或 ID，只能通过再次明确操作找回。具体存储方式由前端决定，不能跨账号、工程或隔离服务复用旧记录。

poll 是 GET 快照的到达顺序，包含故障注入。按当前导出 ID、固定版本和同任务严格递增的安全整数 seq 筛选。revision 与 baseRevision 同时出现必须相同。只接受下标 0、5，即 seq=3 和 4。忽略迟到或重复快照，矛盾数据不得安装或推进游标，应提示异常并重新核对。成功后按 artifactId 取文件，校验 X-Revision 和带引号的 ETag，完成异步检查后再次确认当前选择。样例复用 E01 的占位摘要，仅投影部分字段，实际校验仍含 Range 和字节数。

## 实测差异与复跑

1. **后端基线 897fd8a**。在临时 PostgreSQL 中，按上述步骤执行。同键改 groupId 被归为版本冲突，另将已成功编辑的 fromSourceUs 改为 false 或原始 JSON 数字 0.0，均错误重放 200。原因是 Python 先比较对象相等，再校验命令类型。JavaScript 解析后无法区分 0 和 0.0 的字面形式，这部分由后端请求测试覆盖。
2. **并发交错**。固定 r1 导出在 check_refs 后持有素材行锁，编辑锁 r1 再等待素材。观察 pg_blocking_pids 确认等待后恢复导出。插入 exports 的外键再请求 r1 锁，出现 40P01，任一事务都可能被中止。003ea98 将导出改为先对版本 FOR SHARE，再按序锁素材。编辑和导出均成功，各一次落库。不同键的旧基线编辑与同键重放能分别判定。
3. **独立复核 003ea98**。用 FastAPI TestClient 和临时 PostgreSQL，预置通过验证的单字母合成字节及 r1 引用，不启动媒体执行器。按样例调用 4 次编辑和 3 次导出，核对原回执、错误码、GET P、库内 r1/r2 和唯一导出记录。第一次 202 后以测试夹具将任务推进到 running / verify / seq=3，重放仍为原 202，再 GET 得到 3。运行 ID 按首次回执映射为 export-2。丢包由忽略首次响应模拟，未实际切断 TCP。
4. **客户端核对 7e201e8**。Node 执行 e01.test.mjs 并加载 E01 样例，6 项通过。另在临时副本转译 studio.tsx 的回调，模拟 hooks 与 fetch。编辑丢响应后页面仍为 r1，同键重按恢复，重新挂载也会查 head。409 只向上抛出 code，丢失 currentRevision。重新挂载没有自动续查导出，手动再次点击才按 export-r2 重放并 GET。注入 revision=r2、baseRevision=r1 且下载头为 r2 的矛盾快照时，回调仍安装结果。该异常来自模拟输入，未观测到服务端自行发出矛盾版本。已向前端和评测反馈。

架构根目录执行 `python -B contracts/check.py` 和 `node contracts/check.mjs`。每端回放三套正例，按预期拒绝 50 + 60 + 38 个反例。只验证时序判断，不启动 HTTP、浏览器或数据库。

后端 003ea98 根目录使用该组实验环境、Docker 本地 postgres:16-alpine 镜像执行以下定向用例，实测 8 项通过，另有一条 OpenTelemetry 弃用警告。

```sh
python -B -m pytest -q experiments/backend-import/test_e01.py -k "replay or parallel or concurrent or independent or while_export"
```

前端 7e201e8 根目录以并列工作区只读对照。现有用例覆盖编辑、旧事件、摘要和版本预检，不能替代新时序的浏览器验收。

```powershell
$env:FP_E01_CONTRACT = (Resolve-Path ../architecture/contracts/e01.json).Path
node --experimental-strip-types --test docs/frontend/m1/e01.test.mjs
```

后续浏览器验收应分别在 200 已提交、202 已提交和 jobId 已知三个点断开，恢复后核对界面、网络请求和数据库计数。另用真正独立的提交键测试双标签冲突。未验证跨浏览器会话持久化、真实 SSE 或生产故障恢复。本轮没有重复渲染。
