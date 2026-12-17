# 数据模型与编辑事务

[返回评审](README.md) · 逻辑表草案，沿用 [实体基线](../07-backend.md)。不在此定义时间轴 schema。账户 1:N 工程，工程 N:M 素材，素材 N:1 原件。工程 1:N 版本，版本与任务都能独立保留素材引用。任务 1:N 尝试，多次尝试可共用同一逻辑调用。

## 字段与约束

默认 id 为服务端 UUID 主键，created_at 用 timestamptz。归属表含 owner_id，工程子表含 project_id。外键同时包含归属和工程维度，父表建相应复合唯一键，禁止跨工程挂接版本。U 表示唯一约束。时间、大小和金额用 bigint，时间单位微秒，金额用百万分之一币种单位，单价用定点数并记录舍入规则。结构化负载用带版本 JSONB，状态和检索字段单列。

| 表 | 主要字段 | 约束或索引 |
|---|---|---|
| account / session | login, password_hash, disabled_at, learn_enabled, use_memory / account_id, token_hash, expires_at, revoked_at | U(login)，U(token_hash) |
| project | title, head_revision, archived_at | (owner_id,created_at,id)；初始空版本与工程同事务，head 外键延迟检查 |
| upload / upload_part | name, role, bytes, sha256, part_size, state, expires_at, current_job_id, blob_id, asset_id / upload_id, n, bytes, sha256, object_key | U(upload_id,n)，活动上传按工程、摘要、大小唯一，按到期时间清理 |
| blob | sha256, bytes, storage_key, verified_at, state | U(owner_id,sha256,bytes)，U(storage_key) |
| asset / project_asset | blob_id, origin, rights, rights_version, probe, state / asset_id, role, state | U(project_id,asset_id,role)，同字节可有不同来源许可 |
| rendition | asset_id, kind, transform_hash, engine_version, object_key, sha256, state | U(asset_id,kind,transform_hash,engine_version)，变换摘要含权限版本和依赖 |
| transcript / segment | asset_id, version, lang, model / transcript_id, source_id, in_us, out_us, text, confidence | U(asset_id,version)，U(transcript_id,source_id)，0 ≤ in < out；字幕修改进版本 |
| revision / revision_asset | parent_id, restored_from, schema_version, snapshot, commands, group_id, actor, evidence / revision_id, asset_id, rights_version, transcript_id | U(project_id,group_id)，引用按 asset_id 反查，父与恢复来源限本工程 |
| candidate | job_id, base_revision, commands, evidence, review, state, applied_revision | U(job_id)，禁止重复应用，保留拒绝理由 |
| request_record | scope, operation, key, body_hash, http_status, result_ref, receipt | U(owner_id,scope,operation,key)，scope 为非空工程或账户标识 |
| job | kind, base_revision, parent_job, root_job, input_manifest, work_hash, state, stage, progress, run_after, epoch, worker, lease_until, error, result_ref | (state,run_after,id)，运行中按 lease_until，活动任务按工程+work_hash 唯一 |
| attempt / checkpoint | job_id, epoch, started_at, ended_at, error / root_job, stage, input_hash, output_ref, checksum | U(job_id,epoch)，检查点按根任务、阶段和输入唯一 |
| job_event / artifact | job_id, seq, payload / root_job, job_id, revision_id, profile_hash, object_key, sha256, bytes, state | U(job_id,seq)，U(root_job,profile_hash)，一次导出仅一个规格 |
| consent | purpose, provider, data_scope, allowed_actions, version, expires_at, revoked_at | 索引 (project_id,purpose,version)，保留授权依据 |
| budget / usage_call | currency, period, cap, held, spent / root_job, step_key, request_hash, provider, external_id, consent_id, price_version, units, reserved, actual, state | U(project_id,period,currency)，U(root_job,step_key)，提供方账户内外部流水号唯一 |
| feedback / preference | revision_id, target, action, context, learning_allowed / context, source_ids, confidence, explicit, invalidated_at | 按 owner 和上下文查，删除时禁止来源再次参与学习 |
| audit | actor_id, resource_id, action, request_id, outcome | 按时间和资源查，禁止记录正文和秘密 |

导入任务以 uploadId 关联，base_revision 可空。上传会话先指向已合并的 blob，探测成功事务内创建或复用 asset、关联工程、填入 asset_id 并登记任务成功。探测重试只更换 current_job_id，旧尝试不得修改会话。

任务清单保留输入 ID、摘要、授权版本及选项。撤回反查覆盖活动任务、候选、成片和检查点，可先通过清单与版本引用查询。所有引用清理显式执行，原件和版本禁止级联误删。版本列表按 created_at、id 倒序游标，父链决定历史顺序。

## 一个保存组只有一次提交

1. 网关先认证并检查当前访问权。按操作、目标和规范化请求体计算摘要，保留数组顺序。事务内抢占唯一请求记录，同键并发者等提交后读取。相同摘要回原回执，异摘要 409，先于 head 检查。失败回滚，无半条成功记录。幂等记录与关联业务保留同寿命，删除后保留最小防重标记，不能重放已撤权内容。
2. 客户端按组串行自动保存，未确认时保留命令和键。服务端加载固定基线，按共享规则验证时间、锚点、来源、授权、锁及连带影响。大计算在事务外，提交时锁工程并复核依赖版本。插入不可变快照、命令、引用，以 `UPDATE project SET head_revision=:new WHERE id=:p AND owner_id=:me AND head_revision=:base` 推进，影响非一行则整体回滚并返回当前 head。预览任务和回执同事务写入。
3. 从 r1 发起 AI，人工先保存 r2，AI 只生成基于 r1 的候选。展示差异，需重新定位并验证或基于 r2 重新生成，禁止仅替换 base 重放。自动模式仅在授权覆盖、无待审项且 head 未变时用同一保存流程，冲突保留候选。锁定依赖变化须先由本人明确解锁。
4. 恢复 r1 时以 r2 为父新建 r3，记录 restored_from=r1，重新核权并检查当前锁。缺源则列出替换项。撤销也追加版本。旧快照保留原文，读取时用对应适配器，未知格式只读并提示升级；迁移先在副本重放旧样例，保留可回滚副本。
