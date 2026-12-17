# 前端实际 API 调用与产品化缺口

2026-12-17 · 前端 `8b38d31`，后端 `2e8173a`，架构 `4a1b406`，媒体 `3447d29`。按 [E01 实验](m1/E01.md) 的真实页面与两轮证据核对。后端路径均相对 backend 工作区，草案指 `docs/backend/api.md`（最后修改 `256e282`），实现指 `experiments/backend-import/`。以下建议供两端讨论，未新增路由。

**接入通用工程前，优先解决三个不兼容点。** 页面把工程详情当作完整快照，把素材逻辑字母当作片段引用，又把版本顺序写死为 r1–r4。将地址换成另一个项目也无法打开。其次要对齐可复用上传的返回形状、导出成功的摘要来源和取消的幂等语义。带字幕试渲染目前只能看本地文件。

## 1. 实际调用清单

以下 `P` 为 `/api/v1/projects/synthetic-E01`。`U` 为 `P/uploads/{uploadId}`，`J` 为 `P/jobs/{jobId}`。前端行号相对 [m1](m1/)，可在指定提交用 `git show 8b38d31:docs/frontend/m1/e01.ts` 复核。**实连**表示浏览器发 HTTP 到隔离后端，**固定实验**表示该请求只适用合成工程。两个标记可同时成立。**本地**表示页面或文件计算。**缺失**表示当前 E01 没有相应服务能力，表中另列后端已有但页面没调用的动作。

### 工程、导入和生成

| 实际调用与范围 | 请求、响应和页面行为 | 调用点与服务端依据 |
|---|---|---|
| 本地开发代理 `GET /e01-manifest` | Vite 读十源清单，页面要求键正好为 a–j。代理校验回环来源、去 Cookie、注入临时 Bearer。静态构建没有此代理。 | [vite.config.mjs](m1/vite.config.mjs) 12–48，[studio.tsx](m1/studio.tsx) 133–152，`serve.py` 152–160 |
| 实连固定实验 `GET P` | 初始同步、编辑前后、回执不明、装入成片前读取完整 head 快照。初始化遇 404 `PROJECT_NOT_GENERATED` 可继续导入。其余错误交给页面。校验工程 ID、六段 ajgdhi 顺序、微秒边界及字幕形状，禁止旧版回退。 | [e01.ts](m1/e01.ts) 46–59、119，studio 118–152、161、223–268，`projects.py` 102–108 |
| 实连固定实验 `POST P/uploads` | 本地限制单文件 1 MiB，按 SHA-256 唯一匹配，拒绝重复选择。传 `sourceId,name,bytes,sha256`，name 来自清单，键 `open-{摘要}`。201 新会话或 200 复用后均按 uploadId 查详情。服务按逻辑源复用，未知源 422。 | e01 20–25、109–111，[importer.ts](m1/importer.ts) 8–16，`serve.py` 36–54 |
| 实连 `GET P/uploads`、`GET U` | 列表 items 按 sourceId 与整件摘要对照，重复、陌生来源或摘要不符即拒绝。详情读 state、partSize、parts、jobId，ready 可带 assetId。open 等待重选，非 open 不再传块。列表和详情返回字段不同，不能把 TypeScript 的 Upload 当作两者的完整响应。 | importer 13–16、38–74，studio 103–116，`serve.py` 56–65，`service.py` 57–69 |
| 实连 `PUT U/parts/{n}` | 从 1 开始发送二进制、`X-Part-SHA256` 和键 `{uploadId}-{n}`。按服务端 partSize 切片，逐块核对 200 的 n、bytes、sha256，包括已收块。拒绝重复块号、越界或内容不一致。服务可报 413 PART_TOO_LARGE、422 INVALID_PART、409 PART_CONFLICT/FROZEN。 | e01 28–44、112–113，importer 17–30，`service.py` 71–99 |
| 实连 `POST U/complete` | 键 `complete-{uploadId}`，提交整件 sha256 和有序 `parts[{n,sha256}]`。202 必须同 uploadId、uploaded 且带 jobId。服务按该会话首个合并任务和清单指纹重放。409 MISSING_PARTS 附 missingParts，409 MANIFEST_CONFLICT 或 422 INVALID_MANIFEST 均不能视为完成。页面目前仅报错，需重查会话。 | e01 114–115，importer 31–35，`service.py` 101–131 |
| 实连 `GET J`（导入）、`GET P/assets/{assetId}/verification` | 逐会话读最新任务并匹配 uploadId、jobId。区分 assemble/probe 与 uploadState，任务错误显示 message。ready 可引用，仍需同素材、verify、succeeded、usable 严格为 true 且无 error。pending/running 继续查，failed 提示换原件。刷新循环最多 120 轮，轮间 400 ms，超限提示刷新。 | e01 116–117，importer 38–73，[upload.ts](m1/upload.ts) 24–63、75–87，studio 84–116，`service.py` 133–151、177–193 |
| 实连固定实验 `POST P/generate` | 十源全部通过才发 `{}`，键 `generate-e01`。后端同步调用离线 B1，按固定 r1 快照及绑定复核，失败可为 422 B1_REJECTED。200 返回工程后前端立即请求 r1 导出。该键由前端发送，服务依靠固定 r1 去重。 | e01 118，studio 316–319，`projects.py` 68–100 |

### 编辑、历史和本地试看片

| 实际调用与范围 | 请求、响应和页面行为 | 调用点与服务端依据 |
|---|---|---|
| 实连固定实验 `POST P/edits` 剪辑 | 先 GET head，发现基线已变就安装新版本并停止提交。仅 r1 的 `rippleDelete` 删除 a 源区间 [0,1000000) µs，键与 groupId 都为 e01-cut。200 核对 r2、parentId、groupId，再读固定版和 head。 | e01 60–64、121，studio 221–240，`projects.py` 180–224 |
| 实连固定实验 `POST P/edits` 字幕 | `baseRevision,groupId,commands`，只允许指定 PDF 句的 correctCaption。r2→r3 用 mock-pdf，r3→r4 用 undo-mock-pdf，均追加版本。不同页用独立 UUID 键，同页同次未确认写入保留键。逐项校验 clipMap、orphanIds、invalidated、preview 等，固定版和 head 核对后才提示成功。pending 只表示回执字段。 | [history.ts](m1/history.ts) 24–60，studio 259–272、403–407，`projects.py` 118–224 |
| 实连 `GET P/revisions/{id}` | 编辑后核实目标版本，另可回查 r1 或对照 r2/r3。快照版本不符即拒绝，历史展示不改 head。切换工程版本清播放器、任务、本地草稿和撤销栈。无版本列表或任意回滚。 | e01 120，studio 118–132、253–278、338–355，`projects.py` 109–114 |
| 本地模拟 | 根页模拟探测重试。E01 的词时、字幕浮层、整段草稿、换图、画面锁、候选 f、本地撤销、视图和主题均不提交。只有明确点保存指定纠错才进入上述写入。 | [main.tsx](m1/main.tsx) 79，studio 287–292、362–407，[captions.ts](m1/captions.ts) |
| 本地文件，缺失在线试渲染 | r4 下可选目标 r2/r3/r4。四文件模式核对模拟 result/download。八文件模式读底片、三份版本请求、媒体报告和三份 MP4，复算计划与文件摘要，按 sourceArtifactId、jobId、版本和计划绑定。报告没有正式回执。播放器直接显示已叠字画面，迟到选择丢弃，无普通下载。 | [TrialPreview.tsx](m1/TrialPreview.tsx) 10–52，[trial.ts](m1/trial.ts) 15–96，后端 `TRIAL.md` 与媒体 `docs/media-engine/caption-trial.md` |

### 普通导出、恢复和错误

| 实际调用与范围 | 请求、响应和页面行为 | 调用点与服务端依据 |
|---|---|---|
| 实连固定实验 `POST P/jobs` | 仅 `{"kind":"export","baseRevision":"r2"}` 或 r1 同形请求，初键 export-r1/r2。202 取 jobId，排队回执不证明成功。提交前保存意图，收到编号再更新。同标签页匹配工程、素材集合和版本后，有编号 GET，丢 202 原键同体重放。明确再次导出才生成带 UUID 新键。r3/r4 无按钮，服务直接提交会返回 422 INVALID_EXPORT。 | [recovery.ts](m1/recovery.ts) 7–45，studio 138–151、171–205、322–328，`projects.py` 226–251 |
| 实连 `GET J`（导出） | 350 ms 轮询，匹配任务、版本和递增安全整数 seq，拒绝 revision 与 baseRevision 矛盾。queued/running 后以 succeeded/failed/cancelled 封闭。非取消中连续三次请求异常或总计 130 秒到期显示未确认，可继续查。任务 failed 读取 error.message。 | [monitor.ts](m1/monitor.ts) 7–66，e01 68–72、123，studio 187–219，`projects.py` 252–272 |
| 实连 `POST J/cancel` | 空正文、无键，服务按任务号幂等，200 返回当前快照，未知任务 404。页面抑制并发点击，丢响应仍查同任务。先登记则保留成功，取消先完成则无新成片。失败或取消保留本版旧片，刷新可用 previousJobId 复核。 | e01 124，monitor 45–66，studio 208–219、332–337，`projects.py` 274–284 |
| 实连 `GET P/artifacts/{artifactId}` | 先单字节 Range，要求 206、正确 Content-Range、X-Revision、带引号 ETag 和 1 字节。再全量 200 校验版本、ETag 和实算 SHA-256。重查 head 才创建 Blob，下载与播放共用。服务可返回 404 或越界 416，页面校验失败不装入。 | e01 74–79、125，recovery 46–52，studio 155–170、369，`projects.py` 288 起 |

**错误处理边界。** [e01.ts](m1/e01.ts) 83–106 的 JSON 请求使用 no-store 和 redirect:error，接受任意 2xx 后读 JSON。非 2xx 只保留 status、code、currentRevision。未消费 missingParts、conflictIds、retryable、requestId 或 Retry-After。任务快照内 error 另行处理。普通操作异常统一提示核对服务并刷新，导出 POST 异常连明确拒绝也归入“未取得编号”，尚未区分网络未知与不可重试的 4xx。

编辑例外见 studio 241–252、history 16–22。同键异体 409 KEY_CONFLICT 与旧基线 409 REVISION_CONFLICT 分开提示，重读 head 不可早于 currentRevision。非 409 且 head 未变时抛出原错误，已变化时仅安装新版并标记本次结果未确认。页面不自动重发编辑。双页实测的是版本冲突，键冲突由 [e01.test.mjs](m1/e01.test.mjs) 12–18 注入。

## 2. 逐项对照后端浏览器 API 讨论稿

按草案首表第 1–14 行排列。这里的 P 在产品侧用真实 projectId。优先级 A 为通用工程从导入到下载的最小闭环，B 为相应功能开放前需补的能力。下列验收均为待验证目标。

| 草案项 | 当前差异与最小补齐 | 产品验收 |
|---|---|---|
| 1 · A · POST/GET/DELETE /session | 缺失。改由会话取得身份和 CSRF，区分 401、403、404，登出时清理本用户恢复意图和 Blob。204 不可沿用强制读 JSON 的封装。 | 过期后恢复同一用户操作，切换账号与越权查询不得看到旧工程。 |
| 2 · A · POST/GET /projects，GET/PATCH P | 仅 GET 固定 P。约定空工程、详情与 head 快照的关系。返回 id、headRevision 后可按指定版本读取。前端去掉字母 ID、固定段数和版本表，按返回的父版本及权威 head 判断先后。补列表分页，改名与归档可后置。 | 两个工程分别导入同名文件，重开和跨页保存不串工程。空项目可开始上传。 |
| 3 · A · POST/GET P/uploads，GET U | 补 role、原始 name、分页和权限内去重。草案 200 ready 可能只有 assetId，当前直接使用 opened.uploadId。应分支到独立验证，或约定复用时也返回可查会话。列表需给稳定素材映射。 | 同权复用不发无效 GET 或多余 PUT。跨页重选只补缺块，不同用户不泄露命中。 |
| 4 · A · PUT 分片、POST complete、DELETE U | 前两项实连。约定二进制 Content-Type，保留 missingParts 与幂等重放。缺放弃未完成会话、过期重建和大文件分块摘要策略。 | 丢分片响应后重查，缺块只补对应序号，异体清单拒绝，过期或主动放弃不再写入旧会话。 |
| 5 · A · GET P/assets、GET P/assets/{id}/media | 缺素材列表和代理媒体。独立 verification 已实连但草案首表漏列。保留验证状态、许可、原件与代理身份、时间映射，区分可引用与可处理。 | ready 但验证失败禁止生成和导出，代理失败仍保留原件，撤权后无法继续读媒体。 |
| 6 · B · GET /assets、POST P/assets、DELETE P/assets/{id} | 缺获准片段搜索、角色关联和解除引用。导入返回资产号不能代替项目内使用权。 | 只显示授权区间，已引用素材先报影响，取消操作保留旧工程。 |
| 7 · B · GET /assets/{id}/references、POST revoke、DELETE 素材 | 缺引用清单、撤权、清理确认。按草案在确认时复核引用变化。 | 新增引用后旧确认返回 409，撤权阻断依赖任务及下载。 |
| 8 · A · GET P/revisions、GET 固定版、POST P/edits | 缺历史分页。固定快照和三次命令已接。需通用命令与转录引用、可恢复锚点、失效区间、冲突对象和可查询的写入结果。整版恢复、局部恢复、字幕反向命令分开定义。 | 两页同基线仅一页成功，丢回执按原键核对，历史只读，恢复追加版本且候选基线过期不能应用。 |
| 9 · B · GET 版本 preview、GET candidates/{id} | 均缺。pending 回执未关联可查预览。明确 profile、目标版本、计划、状态、失败原因、候选差异与锁冲突。在线试渲染另见下文。 | 切换版本时旧预览和候选不可覆盖当前选择。只改显示文字不改原始词锚点。 |
| 10 · A · POST/GET P/jobs、GET J、GET J/events | 仅 POST export 和两类 GET 快照。补生成任务的素材选择与输出版本、导出 profileRef 和素材绑定、任务列表。先保留 GET 恢复，SSE 接入时按任务游标补发，跳号回查。 | 关页后能找回固定版任务，乱序与重复事件不倒退，断线不新建任务。 |
| 11 · A · POST J/cancel、resume、retry | 取消实验按 jobId 幂等，草案要求动作键，需统一。resume 未接。探测 retry 服务已有（`service.py` 153–175），仅当前 PROBE_UNAVAILABLE 可首建子任务，重复取已有子任务。页面没调用，根页只模拟。主动新键导出与失败子任务需分开。 | 双击取消与登记竞态只有一个终态。探测重试 202 后换 jobId，不重传，旧任务不得覆盖，非重试错误返回 409 NOT_RETRYABLE。 |
| 12 · A · GET P/artifacts、GET 文件 | 缺列表及通用文件元数据。草案 SSE 成功示例只有 artifactId 等，播放器还要求 sha256。约定从终态或文件元数据取可信摘要。大文件需流式或分段校验，保留版本与权限复核。 | 无摘要、错误 Range/ETag、错版均拒绝。旧文件可在历史查看，不能冒充最新版。 |
| 13 · B · GET/POST consents、DELETE 单项、GET usage | 缺授权范围、期限、撤销和用量。涉及付费任务前明确预算与并发错误。 | 未授权不提交，预算用尽不能自动提额或循环重试。 |
| 14 · B · POST feedback、GET preferences、PATCH/DELETE 单项、PATCH memory | 缺服务。当前主题、视图和本地撤销不产生偏好写入。后续分开控制学习、读取和删除。 | 关闭学习后切换视图无反馈写入，删除后不从历史自动重建。 |

**需要单独定稿的三项。**

1. 生成。草案首表没有实验的 `POST P/generate`。产品侧需明确输入素材、授权、基线、输出快照或候选以及失败恢复。可复用任务模型，先定生成结果是否推进 head，避免页面收到候选就自动导出。
2. 字幕试渲染。若继续离线复核，无需新 HTTP。若开放在线复核，应明确只读样片与正式成片的用途、目标字幕版、底片版本及来源、计划、配置、任务、摘要和可见范围。r2/r4 即使字节相同也不可互换身份。预览清单、试看片和正式导出要能分别判断是否已有字幕，避免双层显示。
3. 正式导出。明确授权范围、可选字幕策略、渲染配置、绑定的版本与依赖。失败时保留上一份已验成片，验收完成后才允许下载。草案的 401/403/404/409/410/413/422/429/503 需要逐类处理，只有明确可重试时才按 Retry-After 重试。结果未知先查原任务或按服务约定同键核对。

### 第 3 项补查 · 已就绪素材能否省略 uploadId

**当前 E01 复用仍返回原 uploadId。** 2026-12-17 按前端 `9da4ac4` 和后端 `2e8173a` 核对。后端 `serve.py:36–54` 命中同一 sourceId 时调用 `service.py:57–69` 的 snapshot，先检查会话归属，再返回 uploadId、state、partSize、parts、jobId，ready 时追加 assetId。草案 `docs/backend/api.md:30` 允许直接返回 ready、assetId，未明确要求省略 uploadId。两次全新隔离库均未收到省略编号的响应。

| 对照 | 观察与边界 |
|---|---|
| 实连 · 合成 a.mov | Node 直接调用页面使用的 [selectFiles 和 refresh](m1/importer.ts)，通过回环 HTTP 访问隔离后端。首次 201 open，首块暂停后重选 200 open，原会话已收 1 块。补齐后两次重选均为 200 ready，uploadId、jobId、assetId 一致。每次选择只 POST 会话并 GET 原详情。再同步时 GET 列表、任务和独立验证。全程 4 次 PUT、1 次 complete。只读数据库统计 uploads/parts/jobs/assets/exports 为 1/4/1/1/0。 |
| 实连 · 缺少认证 | 去掉认证后重选和列表恢复均返回 401 LOGIN_REQUIRED，无素材或上传编号。恢复认证后同一素材重新通过验证。未做跨用户授权实验。 |
| 离线 · 异常与恢复 | [e01.test.mjs](m1/e01.test.mjs) 覆盖同批同内容异名文件在发请求前拒绝、连续重选、同步后验证失败或串素材，以及创建 401、详情 404、验证 403。403、404 为注入响应。 |
| 离线 · 草案最简形态 | 只注入 `{"state":"ready","assetId":"A"}`，`importer.ts:13–15` 无条件取 opened.uploadId，`e01.ts:111` 编码后请求 `GET P/uploads/undefined`，测试替身返回 404。该用例记录当前缺口，通过表示成功复现。底层 `upload.ts:24–36` 能表示此状态，但选择流程在进入独立验证前已失败。 |

**待两端确认。** 若将来采用无编号复用，需明确当前项目的列表如何恢复 sourceId、摘要、assetId 与授权关系。选择时应跳过会话详情、分块和 complete，仍按同一素材重新验证，拒绝无效编号、无权或验证失败。届时把草案对照改为成功复用且不请求缺失的会话号 的断言。当前保留原型与服务契约。

**复跑。** 按 [E01.md](m1/E01.md) 用全新临时目录和空闲回环端口启动后端。无需 Vite，下面的 `$run` 与端口必须对应本次隔离服务。脚本仅在本机读取该目录的临时认证，勿复制整个运行目录。完成后按原说明停止服务。

```powershell
npm --prefix docs/frontend/m1 test
node --experimental-strip-types docs/frontend/m1/reuse-live.mjs $run 18763
if ($LASTEXITCODE) { throw 'reuse' }
$id = (Get-Content -LiteralPath "$run/container-id" -Raw).Trim()
if ($id -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid E01 container' }
docker exec $id psql -X -q -v ON_ERROR_STOP=1 -U postgres --csv -c 'BEGIN READ ONLY; SELECT (SELECT count(*) FROM uploads) AS uploads,(SELECT count(*) FROM parts) AS parts,(SELECT count(*) FROM jobs) AS jobs,(SELECT count(*) FROM assets) AS assets,(SELECT count(*) FROM exports) AS exports; COMMIT;'
```

## 3. 两轮日志怎样复核

2026-12-17 本机临时证据目录为 `%TEMP%\fp-front-967-1217-w-out`（W，取消加单页历史）与 `%TEMP%\fp-front-967-1217-x-out`（X，恢复加双页历史）。两个目录独立，临时数据库均已清理。以下计数取自停服前额外留存的 `full-requests.jsonl`，包含自动验收发出的请求。`requests.jsonl` 在历史测试前已复制，不能靠它核对后续字幕冲突。

| 请求 / 结果 | W | X |
|---|---:|---:|
| POST /jobs 202 ／ 不同键 | 7 / 6 | 4 / 2 |
| GET /jobs/{导出号} 200 | 52 | 7 |
| POST /jobs/{导出号}/cancel 200 | 5 | 0 |
| GET /artifacts/{id} 206 ／ 200 | 5 / 11 | 3 / 5 |
| POST /edits 200 ／ 409 | 3 / 0 | 3 / 1 |
| counts.csv 成功 ／ 取消 | 4 / 2 | 2 / 0 |

- W 第 32/34、53/55 行分别是两组取消与脚本重复请求，78 行是登记抢先后的取消。41–42 行同键重放。对照 lost、restored、drop202、late、winner 等 JSON，成功行 registered/hashes/receipts 各 1，取消行全 0。自动化也会主动查任务和下载校验，GET 数量随轮询变化。
- X 第 9 行剪辑实际返回 200，脚本拦截后页面重读 head。第 10–11 行 r2 丢 202 后重放，第 17 行第二页主动请求同键。第 21–23 行依次为保存 200、另一页 409 REVISION_CONFLICT（currentRevision=r3，retryable=false）、撤销 200。对照 `caption-history-evidence.json` 的 conflict、afterReload、late，迟到的保存响应未覆盖 r4。
- Vite 只记录 /jobs、/jobs/export-…、/artifacts/…、/edits。没有上传、验证、生成、head 或固定快照的完整网络流水。W 的 `browser.json` 记录十源通过，a 复用一块；[smoke.ps1](m1/smoke.ps1) 用浏览器资源条目断言刷新后仅补 39 块。两轮 `trial.json` 均有 3 × 6 组视图主题检查、apiRequests=0、late/rejected=true、head=r4、ledgerUnchanged=true。页面外脚本另读前后 head 和数据库，详见 [trial-check.ps1](m1/trial-check.ps1)。
- 复跑按 [E01.md](m1/E01.md) 设置契约、报告、样片与跟踪变量。分别用新库、新输出目录串行执行 `-Cancel -History -Trial`、`-Recovery -History -Trial`。每轮结束、停服前执行 `Copy-Item "$run/requests.jsonl" "$out/full-requests.jsonl"`，只保留必要证据，勿复制运行目录或令牌。以下命令从前端仓库根执行，复跑时替换两个目录。断言看任务归属、结果和登记数，不要求复现相同轮询次数。

```powershell
foreach ($round in 'w','x') {
  $out = Join-Path $env:TEMP "fp-front-967-1217-$round-out"
  $rows = Get-Content "$out/full-requests.jsonl" | ForEach-Object { $_ | ConvertFrom-Json }
  $rows | Group-Object { $_.method + ' ' + ($_.path -replace 'export-[0-9a-f]+','{id}') + ' ' + $_.status } | Select-Object Count,Name
  $rows | Where-Object { $_.method -eq 'POST' -and $_.path -eq '/jobs' } | Group-Object key | Measure-Object
  Import-Csv "$out/counts.csv" | Group-Object state,registered,hashes,receipts | Select-Object Count,Name
  node docs/frontend/m1/compare-history.mjs "$out/caption-history-evidence.json"
  if ($LASTEXITCODE) { throw 'history' }
  if ($round -eq 'w') {
    node docs/frontend/m1/compare-cancel.mjs $out
    if ($LASTEXITCODE) { throw 'cancel' }
  }
  $trial = Get-Content "$out/trial.json" -Raw -Encoding utf8 | ConvertFrom-Json
  $preview = $trial.preview
  if ($trial.head.revision -ne 'r4' -or !$trial.ledgerUnchanged -or $preview.apiRequests -ne 0 -or
      !$preview.late -or !$preview.rejected -or $preview.rows.Count -ne 3) { throw 'trial' }
  foreach ($row in $preview.rows) {
    if ($row.combinations.Count -ne 6) { throw 'views' }
  }
  Write-Output "$round history and trial passed"
}
```

## 4. 给媒体组的并行故障记录

2026-12-17，上海时间。以下时间来自本机观察和文件时间，未保留带逐行时间戳的 FFmpeg 原始日志。

- 14:51:09，U 轮 `late.json` 落盘，进入“登记先完成”场景。约 14:51:09–14:51:25，同机另起 V 轮生成十源，在 `serve.py setup_sources → e01/generate.py → render.py readback` 失败。脱敏 stderr 依次含 `[rawvideo] ff_frame_thread_encoder_init failed`、`Error sending frames to consumers: Resource temporarily unavailable`、`Nothing was written into output file`，读回进程退出非零，V 未完成服务启动。
- 14:51:25 左右 U 轮仍有 GET 200，随后浏览器报 `timeout winner cancel receipt`。只读查询确认该 r2 任务为 failed，错误 `MEDIA_FAILED`、retryable=false，登记、摘要和回执均为 0。脚本在等待 succeeded 后才会发送这次取消，不能据超时推断取消接口故障。U 的 `%TEMP%\fp-front-967-1217-u-out` 仅有部分证据，未留存该失败任务的完整 worker stderr。
- 两个失败时间重叠，尚不能认定 U 与 V 同一根因。串行新库 W、X 均通过。建议媒体组在隔离环境对比单跑与同时生成时的进程数、线程数、可用提交内存、退出码和各阶段 stderr，按任务及尝试编号关联，避免记录凭据、完整用户路径或原片。
