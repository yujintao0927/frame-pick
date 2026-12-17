# FP02/03 · 重录与排序的局部人工复核

接续 44b3e2d。上一轮已在冻结基线上处理六类语义现象；本轮保持 B1、guarded、polarity、sequence、semantics、review、replay 七个脚本逐字段不变，为“重录双选”和“排序不确定”两类案例提供可回查原话的局部人工复核。只读公开输入与自造中文合成数据，不读评测标签、私有或封存数据，不接服务、模型、评分器或业务数据库。

[复跑命令](../../experiments/ai-director/README.md) · [独立入口](../../experiments/ai-director/manual.py) · [开发对照](../../experiments/ai-director/manual_probe.py) · [测试](../../experiments/ai-director/test_manual.py)

## 调用与边界

使用同一提交的 experiments/ai-director 全目录和 Python 3.10+ 标准库。CLI 核对 director、shuffle、polarity、sequence、review、replay、semantics 七个冻结脚本的 SHA-256；空文件、重复 ID、结构错误、基线漂移或无效回答退出 2 且不输出部分结果。默认基线为 `polarity`，可用 `--base B1|guarded|polarity`。

```powershell
$exp = 'experiments/ai-director'
python -B "$exp/manual.py" --inputs eval/inputs.jsonl                    # 四字段计划 JSONL
python -B "$exp/manual.py" --inputs eval/inputs.jsonl --cases            # 每行局部复核项
python -B "$exp/manual.py" --inputs eval/inputs.jsonl --case E03 --demo  # 该行状态与可选回答
python -B "$exp/manual.py" --inputs eval/inputs.jsonl --case E03 --stdin # 从 stdin 读回答数组
python -B "$exp/manual_probe.py"
python -B -m unittest discover -s $exp -p test_manual.py -v
```

默认命令只输出 id、order、drop、review，便于评测或回归对照；10 条公开输入原序在三种基线上均与 44b3e2d `semantics.decide` 逐字段一致，本模块不自动改动冻结结果。`--cases` 每行给出一条输入的全部局部复核项（caseId、kind、location、refs、texts、reason、allowed、groupDigest）和当前计划；`refs` 由 `review.source_ref` 生成，`texts` 是逐字原话，可用 `review.resolve_ref` 或 `review.py --lookup` 回查。`--demo` 的 examples 为每个复核项独立生成可选回答及其结果；`--stdin` 接收回答对象数组，只按同一输入的当前状态整批处理。

函数入口：`manual.build_state(rows, case_id, base="polarity")` 生成状态；`manual.alternatives(state, case)` 列出该复核项的可选回答；`manual.apply(state, answers)` 返回局部变化；`manual.run(rows, case_id, answers, demo=..., base=...)` 组合前两者。`rows` 为 `director.read_inputs` 返回的样例结构。调用方负责固定依赖版本；本模块不写工程、不生成时间戳。

`--case` 必须配合 `--demo` 或 `--stdin`，单独指定时退出 2，避免误返回全部输入的计划。Python 调用方应保留原始状态，只编辑 `alternatives` 返回的回答。每个回答独立复制原话引用和锚点，修改其中的摘要会被拒绝，也不会改变原始状态或其他备选回答。

## 局部复核项

复核项只从 `semantics.inspect_order` 的审计字段建立，不引入新模型或新文本判断：

1. **重录双选（retake，location=order）**：`released` 中冻结丢弃原因以 `similar_to:` 指向另一段、且两段现已同时入选的等价重录。默认计划保持不变，复核项给出这两段原话，允许保留两句、选一遍、调整先后或暂不处理。
2. **重录待核（retake，location=review）**：仍在 `review` 中且两段构成 `similar_to` 关系的重录组，例如标点差异导致的两遍录音。除保留两句、选一遍、调整先后、暂不处理外，恢复入选时需显式给出插入锚点。
3. **其他局部待核组（review，location=review）**：如数值冲突或证据不足的补充句，沿用 `replay` 的整组保留、选一段、暂不处理规则，不提供调整先后；单段组只允许整组保留或暂不处理。
4. **排序不确定（order，location=order）**：`uncertain` 中未与重录双选重合的未判定片段对，含 `unknown`、`cycle` 等原因。允许维持当前顺序（保留两句）、调整先后或暂不处理；选段保持不变，不提供选一遍。

公开原序中 E01、E04–E10 无局部项；E02 有 2 个排序不确定对（a–d、b–d）；E03 有 1 个数值冲突待核组（a、b）。自造对照中“完整版本优先”的截短丢弃不生成重录双选项。

## 回答、动作与过期拒绝

回答字段与 `replay` 相同：`simulated`、`method`、`inputDigest`、`groupDigest`、`confirmed`、`choice`、`keepRefs`、`afterRef`。`method` 为 `semantics:<base>`；`groupDigest` 绑定 method、本期 brief、完整原计划、复核项 kind/location 和有序原话引用（引用含输入行摘要、片段 ID 和原文摘要）。改动要求、段序、原文、基线或引用后旧回答立即失效，按过期回答拒绝，整批退出 2 且 stdout 为空；不认证回答者身份，也不记录真实用户偏好。

| choice | 适用 | 约束与结果 |
|---|---|---|
| `keepAll` | 全部复核项 | 要求 `confirmed=true`、`keepRefs` 等于该复核项当前有序引用。待核组须在有效锚点后插入并移出 review；已在 order 的重录双选/排序对维持当前相对顺序，`afterRef` 为 null。 |
| `select` | 重录双选、重录待核、多段待核组 | 要求 `confirmed=true`、`keepRefs` 恰为复核项中一段；其余进入 drop。待核组按 `replay` 锚点规则插入；已入选重录对保留所选段的原位置并移除另一段。排序不确定对不允许选边。 |
| `reorder` | 重录双选、重录待核、排序不确定 | 要求 `confirmed=true`、`keepRefs` 是复核项全部引用的一种新排列且不同于当前顺序；重录待核仍需显式锚点。已入选对只在这些片段当前占据的位置槽内换序，`orderChanges` 记录前后顺序。 |
| `defer` | 全部复核项 | 要求 `confirmed=false`、`keepRefs` 为空、`afterRef` 为 null；计划不变，该复核项保持 pending，退出码 3。 |

- **组外顺序不变**：每个动作只改动本复核项成员；待核组插入不改变原有 order 中片段的相对顺序；已入选对的选择只移除未选段，调整先后只重排本复核项占据的位置槽，组外片段相对顺序保持原样。探针对每个动作显式核对，`outsideViolations` 为 0。
- **锚点**：待核组沿用 `replay` 规则，已有 order 时 `afterRef` 必须是当前 order 中某段的引用，空 order 时为 null；多个确认回答不能共用同一插入位置；锚点被同批选择删除时拒绝。
- **重叠与冲突**：两个待执行的已入选局部动作共享片段时返回 `overlappingLocalCases`；同批确认的保留/调整顺序若互相冲突返回 `conflictingLocalOrder`。被重录 `select` 删除的片段若使其他未回答的排序项失去意义，该项列入 `moot`，不阻塞整批完成。
- 未回答或 `defer` 的复核项留在 `pending`，状态为 `needsReview`、退出码 3；全部确认且无 pending 时为 `replayed`、退出码 0；无复核项时无回答也返回 `replayed`。响应另含 `after`、`changes`、`orderChanges`、`pending`、`moot`、`sources`，供逐项复核。

## 复用 review 和 replay

原话引用统一使用 `review.source_ref` / `review.resolve_ref`；回答格式与 `replay` 一致，待核组的 `keepAll`、`select`、`defer` 及锚点校验直接调用 `replay.validate_answer`，新增的 `reorder` 对已入选对只做位置槽重排，不作为新的自动选边规则。所有复核项默认计划不变；不替编辑自动选择哪遍更好、哪句更真或哪段先进。

## 自造对照与指标

`manual_probe.py` 使用 9 组自造中文文本，覆盖重录双选、重录待核、完整优先控制、同一步补充排序、循环先后关系、单位不匹配、多引述来源、数值待核组、单段条件待核组。每组依次跑原序、固定种子 1729 的 4 套重命名 ID 和全部非原序排列。共 106 个状态，其中 100 个有复核项，6 个无复核项。每个状态都回查原话，检查无回答时计划不变，并对存在的复核项测试全部可选回答、非法与过期回答拒绝、整批确认与单组暂缓。另在原序中抽查重叠换序的整批拒绝。

| 指标 | 数值 |
|---|---:|
| 复核项（含变序/重命名状态） | 120（重录 38、待核 12、排序 70） |
| 动作检查 / 备选回答 | 436 / 436（全部保留 120、选一遍 88、调整先后 108、暂不处理 120） |
| 原话引用回查 | 578，失败 0 |
| 过期、篡改或其他非法回答检查 / 拒绝 | 2434 / 2434 |
| 重叠局部项检查 / 拒绝 | 1 / 1 |
| 整批确认通过 / 单组暂缓保持待核 | 100 / 100 |
| 组外顺序翻转 | 0 |
| 重命名状态 / 结构变化 | 36 / 0 |
| 变序状态 | 61 |

- 公开输入与自造对照的所有引用都由 `review.resolve_ref` 查回原文；公开 E03 的引用也可用 `review.py --lookup` 查回。
- 表中指标只统计自造文本。公开原序另由单元测试验证。变序样本含同一文本的重复测量，不能据此推断评测集准确率。

## 局限与下一步

- 仅基于文本线索和冻结基线，不判断口播质量、语气真伪、画面证据或哪遍重录更好；事实真伪仍需人听人看并核对原话。
- 排序不确定项来自冻结 `sequence.resolve` 的未判定对；重叠多个未判定对的变序必须给出一致回答，冲突时整批拒绝，不能在一个批次内随意叠加互相矛盾的换序。
- 本模块只提供可复跑的离线局部复核与回放，不接入 E01、共享协议、渲染、数据库、记忆或任何外部服务；独立留出与封存验收仍由评测组负责。
