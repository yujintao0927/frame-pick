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

## 编辑器对接前的只读示例

在仓库根目录运行以下两条命令。只需本分支、Python 3.10+ 和公开合成输入。脚本复用 `manual.build_state`、`alternatives`、`apply` 和 `review.resolve_ref`。输出中的 `proposal` 是本组内存示例，`answer` 沿用原有八字段。外层绑定由示例保存，不能作为客户端提交的可信凭据。

```powershell
python -B experiments/ai-director/editor_probe.py
python -B -m unittest discover -s experiments/ai-director -p test_editor_probe.py -v
```

| 核对对象 | 现有字段与本例做法 | 实际接入还缺什么 |
|---|---|---|
| 原话 | 用 `inputId + inputDigest + segmentId + segmentDigest` 回查整句。按 `method`、`groupDigest` 和完整引用校验回答。暂缓时从复核项取引用，不能靠空的 `keepRefs` 定位 | 输入行摘要不代表素材字节摘要。缺可信的来源、授权、素材和源区间映射 |
| 工程 | 前端 `9da4ac4:docs/frontend/m1/e01.ts` 的 Project 有 `projectId/revision/clips`。本例把提出时的 revision 存为 `baseRevision`，与模拟的当前 head 比较 | manual 无工程号和版本。实际需要权威 head、锁和事务内复核。历史页展示的版本不能证明当前 head |
| 片段 | 前端 E01 校验固定工程、六段和 `clip.id === clip.assetId`。架构 `211ff12:docs/architecture/contract.md` 区分素材和实例。示例显式列出不同的 `assetId` 和 `clipId`，后者对应 `clips[].id` | manual 无片段实例及 `inUs/outUs/startUs`。待核源未上轨时没有可用实例，选中后仍需服务端分配。剪辑后即使 ID 保留也要重新核验版本 |
| 转录 | 前端同版 `m1/captions.ts` 与架构同版 `docs/architecture/captions.md` 用 `clipId` 区分实例，用 `transcriptRef` 和有序 `wordIds` 回查词。本例只模拟转录版本 | 缺可信转录绑定、词 ID、词时与置信度。不得从文字、字母或 E01 模拟字幕推算回听时间 |

三次回放各自从原计划开始。所有工程、素材、实例和转录标识均为虚构，未构造可导入 E01 页的快照。

1. E03 的 `review:a+b` 回查出“我一共投了十份。”和“我一共投了十五份。”。演示选择第一句，a 从待核转入候选，b 转入丢弃。原序为空，`afterRef=null`。没有已知实例，`clipOrder=null`。选择只演示动作，不判定实际投递数。
2. E03 暂缓时保持原待核组，`pending=["review:a+b"]`。不产生候选片段。
3. E02 将 `order:a+d` 换序，原 a、b、d 变为 d、b、a，对应 clip-91、clip-25、clip-17。b 仍居中，c 仍丢弃，`order:b+d` 继续待核。只查看整句和候选实例顺序，未计算时间轴。

两次反例复用第三次的回答，保持输入摘要、原话和实例不变。模拟剪辑后 head 从 rev-8 变为 rev-9，返回 `staleRevision`。另从 rev-8 单独替换 d 的转录 mock-43 为 mock-44，返回 `staleTranscript`。两者均在调用 `manual.apply` 前拒绝。测试还覆盖串工程、同源换实例、换素材和暂缓时转录变化。外层检查只在此示例生效，单独调用 manual 无法发现工程变化。

输出恒为 `simulated=true, reviewOnly=true, written=false`。`replayed` 只表示本轮文本复核结束。缺少可执行命令、写入回执和新版本，未调用编辑、预览或播放服务，也未验证真实并发保存。

### 多轮回答与撤回

复跑上面的 `test_editor_probe.py`。每轮从同一份原计划和当前仍有效的整批回答计算。单独传第二条回答会丢掉第一条的确认。撤回就从批次移除该组，改选就替换该组，不能把上轮的 `after` 当成新基线继续交换。

E02 原序为 a、b、d，c 始终丢弃。下表按原计划解释“保留”。测试对每格都先回答一组，再带上另一组重算，并反向复跑，共 18 条路径。

| a/d 的回答 ＼ b/d 的回答 | 保留 | 换序 | 暂缓 |
|---|---|---|---|
| 保留 | abd，完成 | adb，完成 | abd，待核 b/d |
| 换序 | 顺序冲突，拒绝 | 两次换序共享 d，拒绝 | dba，待核 b/d |
| 暂缓 | abd，待核 a/d | adb，待核 a/d | abd，两组待核 |

换 a/d 后 b 仍在原位，但 d 已经移到 b 之前。此时 `pending` 表示 b/d 尚未确认，不能把原来的“保留 b 在 d 前”解释为维持屏幕上刚看到的顺序。若要完成两组，可撤回 a/d 换序，再确认 a/d 保留和 b/d 换序，结果为 adb。冲突批次没有部分结果，调用方可继续展示上次成功的预览。

- 同一批次独立回放多次结果相同。同批重复提交某组或并存该组的新旧选择均拒绝。E03 先选 a，撤回恢复两句待核，再选 b，只丢弃 a。
- 同版撤回或改选后，旧回答应从草稿移除。单独调用 `manual.apply` 没有草稿轮次或撤销记录，重放旧回答仍会通过。下方会话示例在外层处理这一限制。
- 换工程、换版、换实例、换素材或换转录后，旧提案连同暂缓都须失效。E03 换版后新旧暂缓回答的八个字段完全相同，只有外层版本校验能拒绝旧提案。需重新定位并生成提案，不能只改旧提案的版本号。原话、顺序、要求或基线改变时，仍由 manual 核对输入和组摘要。

### 同版撤回与迟到结果保护

[内存会话](../../experiments/ai-director/session_probe.py)只模拟单进程内串行到达的编辑器事件。运行以下命令查看 E03 的三次预览并复验 E02、E03 的交错路径。

```powershell
python -B experiments/ai-director/session_probe.py
python -B -m unittest discover -s experiments/ai-director -p test_session_probe.py -v
```

1. 用 `Session(rows, head, key)` 固定公开输入和模拟工程。显示选项时调用 `action(case_id, choice, segment)`，把返回的一次性对象绑到按钮。仅 select 指定片段。迟到回调只能携带当初的对象，不得按旧选择重新调用 action，否则会被视为新意图。
2. `start(token)` 消费对象，按组摘要替换、暂缓或撤回回答。连续操作沿用尚未展示的有效回答全集，每次从原计划重新计算。撤回立即清除先前生成的按钮对象，可取消尚未返回的首次选择。旧按钮返回 `staleAction`。
3. `finish(ticket)` 只接收本会话最新一次计算的凭据，重新核对输入摘要、工程、版本和绑定后，同时更新回答与预览。重复、跨会话或被后续操作替代的结果返回 `staleResult`。冲突或上下文变化时，丢弃未展示的计算，保留上一次成功的快照。切换工程或输入需新建会话。旧快照只供对照。

E03 先选 a，撤回，再选 b。旧选项与迟到的保留两句结果均被拒绝，最终仅 b 入选。E02 连续保留 a/d、交换 b/d，即使首次结果还未展示也能完成两组。随后撤回 a/d、保留 b/d，只剩 a/d 待核。示例无服务、持久化或并发写入，凭据仅在本进程有效，不能用于跨页鉴权。

### 局部复核的可达范围

在 `adb619e` 的入口上使用两组独立自造文本。运行下列命令可查看每个目标的回答示例、剩余待核项及单独存放的人工提案。无需评测文件或外部服务。

```powershell
python -B experiments/ai-director/reachability_probe.py
python -B -m unittest discover -s experiments/ai-director -p test_reachability_probe.py -v
```

两个样例均只有排序对。每对可保留、换序、暂缓，也可不回答。脚本穷举笛卡尔积，逐批调用 `manual.apply`，检查外侧 start、end、原有选段和丢弃列表。每组至多一条回答，入口按组摘要归集，整批到达顺序不增加可达目标。会话从原计划重算，连续点击也不能叠加多次交换。此结论限于这两个样例。

| 样例和口径 | 批次 | 完成 | 仍待核 | 换序重叠拒绝 | 保留顺序冲突拒绝 |
|---|---:|---:|---:|---:|---:|
| 滤纸，含未回答 | 64 | 3 | 46 | 10 | 5 |
| 滤纸，每对均回答，含暂缓 | 27 | 3 | 14 | 7 | 3 |
| 瓶盖，含未回答 | 4 | 2 | 2 | 0 | 0 |
| 瓶盖，每对均回答，含暂缓 | 3 | 2 | 1 | 0 | 0 |

每例第二行是第一行的子集。下表只写中间段。输出 `witness.choices` 按 `caseIds` 排列，null 表示未答。测试逐条复放可达目标的回答。

| 自造目标 | 结果 | 原因 |
|---|---|---|
| 滤纸原序 wet、fold、place，或仅交换相邻两句 | 可完成，共 3 种 | 其余两对的原先后关系成立 |
| place、fold、wet | 只能预览 | 交换首尾后，wet/fold 和 fold/place 都反向。确认原顺序会冲突，再交换则共享片段，两对仍待核 |
| fold、place、wet 或 place、wet、fold | 不可达 | 两种循环移位都需移动三句，三个排序对中任意两对都共享片段，最多执行一次交换 |
| 两遍盖瓶盖的提醒 | 两种双句顺序都可完成，任一单句均不可达 | 冻结入口只生成排序对，没有 select。文本相似不足以授权删句 |

**离线补救**只记录明确的人工作用范围。三句示例用完整原话引用提出“折好、放入、润湿”的 `suggestedOrder`，重复、缺失、过期或组外引用会被拒绝。瓶盖示例把编辑指定的第二遍记为 `preferredRef`，两句原话都留给人工比对。两种提案的 `current` 均与空回答回放一致，保留全部待核项。它们没有写入能力，也不代表原入口已能完成目标。

### 显式选择插入位置

上方专项命令同时运行 `ExplicitPosition`。自造清单中，纸张和人数分别有两句数量冲突。原计划只入选 open、next。`18a5d86` 的会话沿用 `manual.alternatives` 提供的末段位置，两个 keepAll 都接在 next 后，两种到达顺序均报 `ambiguousInsertionOrder`。整批入口原本就能接受不同的 `afterRef`。

现在仅离线会话增加 `s.anchors()` 和关键字参数 `after_ref`。前者按当前预览顺序列出仍保留的原计划整句引用副本，不包含刚插入的句子。确认待核组且原 order 非空时必须显式选择，缺失或引用不符均报 `invalidAnchor`。空 order、暂缓、撤回及已入选对的操作不接受非空位置。原有 `manual` 示例及默认候选不变。

```python
# 对应 test_reachability_probe.py 中的自造清单和两次明确选择
s, _ = inventory_session()
positions = {ref["segmentId"]: ref for ref in s.anchors()}
s.finish(s.start(s.action("review:pa+pb", "keepAll", after_ref=positions["open"])))
result = s.finish(s.start(s.action("review:na+nb", "keepAll", after_ref=positions["next"])))
```

两种到达顺序都得到 open、pa、pb、next、na、nb，组外 open 仍在 next 前。若显式共用位置，第二次提交被拒绝，保留第一次成功的预览。改选位置从原计划重算，撤回恢复待核，迟到结果不能回填。混合重录对照另验证删除正被引用的锚点会报 `anchorMissing`，撤回插入后再删除则该位置消失。同版换片段实例时拒绝旧结果，不猜替代位置。

## 局限与下一步

- 仅基于文本线索和冻结基线，不判断口播质量、语气真伪、画面证据或哪遍重录更好；事实真伪仍需人听人看并核对原话。
- 排序不确定项来自冻结 `sequence.resolve` 的未判定对；重叠多个未判定对的变序必须给出一致回答，冲突时整批拒绝，不能在一个批次内随意叠加互相矛盾的换序。
- 本模块只提供可复跑的离线局部复核与回放，不接入 E01、共享协议、渲染、数据库、记忆或任何外部服务；独立留出与封存验收仍由评测组负责。
