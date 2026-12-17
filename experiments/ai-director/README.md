# W04 离线实验

从仓库根目录运行。B0、B1 和评分投影仅需 Python 3.10+ 标准库。输出目录必须不存在，避免旧结果混入。仅输入公开合成数据。详细结果见 [实验报告](../../docs/ai-director/README.md)。

```powershell
$exp = 'experiments/ai-director'
$run = "$exp/runs/demo"
python -m unittest discover -s $exp -v
python "$exp/director.py" "$run/core"
# 评分依赖 evaluation 0bc3261。合入后将下行改为 $ev = 'eval'
$ev = '../evaluation/eval'
python "$ev/score.py" "$run/core/B0.jsonl"
python "$ev/score.py" "$run/core/B1.jsonl" --out "$run/b1-report.json"
python "$exp/director.py" "$run/edge" --inputs "$ev/edge/inputs.jsonl"
python "$ev/score.py" "$run/edge/B1.jsonl" --edge
```

修订版 director.py 的 SHA-256 为 `36ced8e9b29bb9cfabd0fc67bf7208f31ca36f2935b91341e83a4c7999bb31e1`（LF）。用 `Get-FileHash "$exp/director.py"` 核对。主集和边界集共 15 条 id/order/drop/review 与 evaluation 0bc3261 的 B1-retest 和 B1-retest-edge 快照逐项一致，metadata 不参与比较。

回放初版可在独立检出 4b6c766 后使用相同的 director.py 命令，或直接用 evaluation 的 snapshots/B1-core.jsonl 与 B1-edge.jsonl 作为评分器 --against 输入。

## FP02/03 · 语义对照与局部回退

[semantics.py](semantics.py) 接续 e4dd26a，在冻结基线上做等价重录、强调、疑问与断言、引述反驳、条件否定和新增补录的本地合成对照。只读输入文本和本期要求，不改 B1/guarded/polarity/sequence，不读评测标签、私有或封存数据，不接服务或模型。[实验说明](../../docs/ai-director/semantics.md) 分列原序、只改命名、只改顺序下的双选、误删必保、额外待核、选边和剩余顺序，并给出 review/replay 局部回退记录。

```powershell
$exp = 'experiments/ai-director'
python -B "$exp/semantics.py" --inputs eval/inputs.jsonl
python -B "$exp/semantics.py" --inputs eval/inputs.jsonl --audit
python -B "$exp/semantics_probe.py"
python -B -m unittest discover -s $exp -p test_semantics.py -v
```

独立评测只用第一个命令，将 --inputs 换成评测进程准备的纯输入 JSONL；--base 可选 polarity（默认）、B1、guarded。标准输出 UTF-8 JSONL，每行只有 id、order、drop、review。第二个命令额外输出顺序证据、恢复项、未判定对和 review 原话引用；引用由 review.source_ref 生成，可用 review.resolve_ref 查回。Python 调用 `semantics.decide(segments, brief, base="polarity")` 返回三字段计划。证据不足时保留基线或局部待核；探针复用 replay 的 keepAll/select/defer 验证局部组不会自动选边。

## FP02/03 · 重录与排序的局部人工复核

运行 `python -B experiments/ai-director/reachability_probe.py` 枚举两组自造文本的全部回答组合，查看[哪些目标能完成、只能预览或无法表达](../../docs/ai-director/manual.md#局部复核的可达范围)。补救示例保留原计划与待核状态。

运行 `python -B experiments/ai-director/session_probe.py` 查看[同版撤回与迟到结果保护](../../docs/ai-director/manual.md#同版撤回与迟到结果保护)。仅在内存中演示撤回、再选和拒绝旧回调。

编辑器对接前可运行 `python -B experiments/ai-director/editor_probe.py`，查看 E03 选一遍或暂缓、E02 换序及两种过期拒绝。[字段映射与限制](../../docs/ai-director/manual.md#编辑器对接前的只读示例)说明哪些标识仅为模拟。示例只输出候选，不播放、不写工程。

[manual.py](manual.py) 接续 44b3e2d，保持 B1、guarded、polarity、sequence、semantics、review、replay 冻结不变。在冻结语义计划上为重录双选、重录待核和排序不确定对生成可回查原话的局部复核项，支持保留两句、选一遍、调整先后、暂不处理、过期拒绝及组外顺序不变。只读公开输入或自造合成数据，不接服务或模型，不读评测标签、私有或封存数据。[实验说明](../../docs/ai-director/manual.md) 列出全部复核规则、动作与自造对照指标。

```powershell
$exp = 'experiments/ai-director'
python -B "$exp/manual.py" --inputs eval/inputs.jsonl
python -B "$exp/manual.py" --inputs eval/inputs.jsonl --cases
python -B "$exp/manual.py" --inputs eval/inputs.jsonl --case E03 --demo
# 将 --demo 中的 answer 组成 JSON 数组后经 stdin 传入
python -B "$exp/manual.py" --inputs eval/inputs.jsonl --case E03 --stdin
python -B "$exp/manual_probe.py"
python -B -m unittest discover -s $exp -p test_manual.py -v
```

默认输出 UTF-8 JSONL，每行只有 id、order、drop、review，与 44b3e2d `semantics.decide` 在三种基线上逐字段一致。`--cases` 单独输出每行复核项、原话引用与文本；`--demo` 输出状态和各复核项的可选回答；`--stdin` 接收回答数组，仍有 pending 退出 3，全部确认退出 0，过期、篡改或冲突回答整批拒绝退出 2 且 stdout 为空。函数入口为 `manual.build_state`、`manual.alternatives`、`manual.apply` 和 `manual.run`；复用 `review.source_ref` / `review.resolve_ref` 回查原话，待核组沿用并调用 `replay.validate_answer` 的 keepAll/select/defer 与锚点规则。

## FP02 · 固定选段后的顺序恢复

[sequence.py](sequence.py) 只对指定基线已经入选的片段排序。[实验报告](../../docs/ai-director/sequence.md) 说明关系证据、不可检和多解的统计口径。

```powershell
$exp = 'experiments/ai-director'
python -B "$exp/sequence.py" --inputs eval/inputs.jsonl --base B1
python -B "$exp/sequence.py" --inputs eval/inputs.jsonl --base B1 --audit
$r = python -B "$exp/sequence_probe.py" | ConvertFrom-Json
$r.B1, $r.guarded, $r.polarity | Select-Object synthetic,originals,variants | ConvertTo-Json -Depth 5
python -B -m unittest discover -s $exp -p test_sequence.py -v
```

独立评测只用第一个命令，替换 --inputs 为纯输入 JSONL，--base 可选 B1（默认）、guarded、polarity。标准输出 UTF-8 JSONL，每行只有 id、order、drop、review。第二个命令单独输出顺序证据，不直接交给评分器。Python 调用 `sequence.decide(segments, brief, base="B1")` 返回三字段计划，segments 为按输入顺序建立的片段 ID 到原文的字典。也可直接传入已复核的三字段计划，用 `sequence.recover(segments, brief, plan)` 取得含 plan 的审计记录。禁用实验时直接用原基线即可。

## FP02/03 · 同一陈述的正反冲突

[polarity.py](polarity.py) 是独立离线候选。只将 guarded 中疑似正反冲突的片段及关联重录放入待核，不调整组外片段的相对顺序。[实验说明](../../docs/ai-director/polarity.md) 分列漏拦、误拦、待核与顺序变化。

```powershell
python -B experiments/ai-director/polarity.py --inputs eval/inputs.jsonl
$r = python -B experiments/ai-director/polarity_probe.py | ConvertFrom-Json
$r.pairs.counts, $r.pairs.orderVs, $r.public | ConvertTo-Json -Depth 6
python -B -m unittest discover -s experiments/ai-director -p test_polarity.py -v
```

评测调用第一个命令，将 --inputs 换成评测进程准备的纯输入文件。标准输出是 UTF-8 JSONL，每行只有 id、order、drop、review。也可在本目录导入 `polarity.decide(segments, brief)`，传入按输入顺序建立的片段 ID 到原文的字典和要求字符串，返回 order、drop、review。只有 CLI 核对冻结脚本的文件摘要。第二个命令仅复跑本组自造样例和公开输入，不用于独立评测。

## FP02/03 · 模拟编辑者的选择回放

[replay.py](replay.py) 从公开输入和本组的 shuffle-inputs.jsonl 重算待核组。默认使用 3b9d8f5 的 guarded，也可指定 `--method B1`。两份脚本均校验 SHA-256。所有回答都标为 `simulated: true`，每次从冻结方案独立回放，不记录用户偏好，不生成工程。

从仓库根目录运行。PowerShell 示例选取第二个模拟回答，只演示数据流。

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$entry = 'experiments/ai-director/replay.py'
python -B $entry E03
if ($LASTEXITCODE -ne 3) { throw '未确认时应保持待核' }
$demo = python -B $entry E03 --demo | ConvertFrom-Json
$demo.examples | ForEach-Object { $_.after | ConvertTo-Json -Compress -Depth 5 }
$answer = $demo.examples[1].answer
ConvertTo-Json -InputObject @($answer) -Depth 10 -Compress | python -B $entry E03 --stdin
if ($LASTEXITCODE -ne 0) { throw '回放失败' }
ConvertTo-Json -InputObject @($answer,$answer) -Depth 10 -Compress | python -B $entry E03 --stdin
if ($LASTEXITCODE -ne 2) { throw '重复回答应被拒绝' }
python -B $entry supplement --method B1 --demo
python -B $entry supplement --demo
python -B -m unittest discover -s experiments/ai-director -p test_replay.py -v
```

| 输入 | 模拟回答 | 可核对的局部变化 |
|---|---|---|
| E03 | 只选 a 或只选 b | 在“我一共投了十份。”与“我一共投了十五份。”中保留指定句，另一句转入 drop，仍可按 sources 找回 |
| E03 | 两句都留 | 顺序 a、b。只记录编辑选择，两句话仍有事实分歧 |
| E03 | 暂缓或无回答 | 两句仍在同一待核组，changes 为空 |
| supplement | 恢复或暂缓 | B1 误删“补充第一步，填错后别点重新来。”，没有待核组。guarded 暂停 note，明确选留且指定 step 为前段后才恢复为 step、note |

`--demo` 返回各自独立的 examples，退出 0。只将所需的 answer 对象组成 JSON 数组交给 `--stdin`。不传回答或传空数组都不改变方案。查看 before、after、changes 和 sources 中的原话引用。仍有任何组未决时返回 needsReview 和退出码 3，全部处理后返回 replayed 和退出码 0。该状态不表示事实已查证或获准发布。

- 每个 groupDigest 绑定方案名、完整原决定和该组全部有序原话引用。引用沿用 review.py 的输入行摘要、片段 ID 和原文摘要。改变要求、段序、原文或方案后须重新核对。摘要用于检测错绑和过期，无法认证回答者身份。
- select 仅限多段组中明确选一，keepAll 按原组顺序完整保留，两者都要求 confirmed 为布尔真。已有保留段时必须用 afterRef 指定其中一段，演示用末段，空轨时填 null。defer 要求 confirmed 为假、keepRefs 为空且 afterRef 为 null。
- 只在指定位置插入已确认的段。其余保留段、原有删除项和未处理组各自保持相对顺序。重复键、同组多答、错组、过期、含糊的插入顺序或无效字段一律整批拒绝，退出 2，标准输出为空。多组不能共用插入位置。独立进程之间没有写入或去重状态。

## FP02 · 乱序实验

运行 `python experiments/ai-director/shuffle.py`。可选 `--out experiments/ai-director/runs/shuffle.json` 保存逐次输入顺序、基线决定、离线候选和待核原因，要求文件尚不存在。[复跑与结果](../../docs/ai-director/shuffle.md) 分列导入 ID、到达顺序、逻辑 ID 与转录顺序。此实验不改变 B1 和 E01 服务。

## FP02/03 · 原话与决策复核

[review.py](review.py) 只读公开合成输入，复用冻结的 B1。它输出解释，不写工程，也不调用 E01 服务入口、评分器或模型。省略编号时复核全部输入。默认输出中文，`--json` 输出 UTF-8 数组。

```powershell
$review = 'experiments/ai-director/review.py'
python $review E01 E02
python $review E03
if ($LASTEXITCODE -ne 3) { throw '争议样例应暂停' }
python -m unittest discover -s experiments/ai-director -p test_review.py -v
```

| 退出码 | 含义 |
|---|---|
| 0 | 已生成记录且所选样例没有 B1 争议组，或已查回一条原话。未检查媒体、权限或可发布性 |
| 3 | 有待审组。报告仍可读，组内原句均不入选、不删除。禁止自动采用，其他已决定的片段仍可复核 |
| 2 | 选择、引用、输入或候选不匹配。错误写 stderr，stdout 不输出部分报告 |

用上方生成的 B1 文件复核并找回被排除的原句。也可省略 `--decisions` 直接重算。传入文件时会校验全部行，包括未选中的行。按样例 ID 匹配，拒绝缺少所选样例、重复 ID、过期输入，以及与重算结果不同的顺序、分组、理由或关联。

```powershell
$report = python $review E01 --decisions "$run/core/B1.jsonl" --json | ConvertFrom-Json
$ref = ($report.records | Where-Object { $_.ref.segmentId -eq 'f' }).ref
$ref | ConvertTo-Json -Compress | python $review --lookup
```

每条 records 记录中的 text 逐字取自原始输入，action 对应保留、排除或待核。related 仅在同一输入内引用其他段。rule 和 reason 解释决策，limit 列出证据局限。ref 同时绑定输入 ID、输入行 SHA-256、片段 ID 和片段 ID 与原文组成的 JSON 数组摘要。查回时只使用当前输入，拒绝把 f 的引用改指 g。摘要用于检查一致性，不证明来源身份。找回的是整段原话，未执行时间轴恢复，也不产生时间戳或模型置信度。

**读报告时区分证据和推断**

- E01 的 g 讲“写清自己做了什么”，d 以“补充第二步”开头，补明团队成果中的个人贡献。B1 依据标记将补充与主句分开，按步骤排序后 d 紧跟 g。f 与 g 的动宾句和把字句命中同一重录规则，g 在输入中排第 4，f 排第 8。交换两者的输入位置会改变选择。字符重合度没有决定胜负，现有文本也无法评价哪遍口播更好。
- E02 的“我不建议裸辞。”与“真的，不建议。”整段保留。复核器只标出部分明确的分句开头和相邻重复措辞。去掉本期强调指令，本例仍会保留两句。不能据此判定已识别语气，或保证任意否定句都不会误删。
- E03 同组展示“我一共投了十份。”与“我一共投了十五份。”。同一轮来自本期说明，B1 仅按替换数字后的句式分组。它无法判定哪个数正确，数字写法和标点变化也可能造成误报或漏报。待审样例不会得到自动选定的版本。

## E01 后端离线入口（第三轮）

Python 3.10+ 标准库，从仓库根目录运行。每个子进程只处理一个 UTF-8 JSON 请求，stdin 写完后关闭。无需先生成 B1 文件。下列演示使用占位 ID 与摘要，不能作为真实素材核验凭证。

```powershell
$entry = 'experiments/ai-director/e01.py'
python $entry --example | python $entry
python -m unittest discover -s experiments/ai-director -p test_e01.py -v
```

后端用固定脚本绝对路径调用，传入项目内两份独立记录。请求只允许这两个数组，各十项，包含最终排除的素材。数组顺序不限。

| 数组 | 每项字段 | 取值来源 |
|---|---|---|
| bindings | sourceId、assetId、digestRef | 合成清单的逻辑源、该源的上传回执实际 ID、导入前文件 SHA-256 |
| imports | sourceId、assetId、digestRef、durationUs | 项目内独立重查的来源、入库 ID、原件 SHA-256 和实测整数微秒时长 |

两个数组内各自要求逻辑源、实际 ID 和摘要唯一。此约束仅针对十段不同的 E01 合成源。实际 ID 沿用媒体 worker 的标识格式，摘要为 64 位小写十六进制。按 sourceId 交叉验证 ID 与摘要，禁止按文件名或下标配对。时长需与合成清单逐条相符。

```python
import json
import subprocess
import sys

def decide(entry, bindings, imports):
    request = json.dumps(dict(bindings=bindings, imports=imports)).encode("utf8")
    proc = subprocess.run([sys.executable, "-B", entry], input=request,
                          capture_output=True, timeout=5)
    result = json.loads(proc.stdout)
    if proc.returncode or set(result) != {"decision", "project", "resolvedClips"}:
        raise ValueError(result.get("error", "invalidResponse"))
    return result
```

成功退出 0，stdout 单行 JSON。decision 是固定 B1 的实际 E01 行，含 metadata。project 保留 synthetic-E01、r1 和逻辑 ID。resolvedClips 只替换每个 clip 的 assetId，顺序由 B1 决定，id 和时间不变。禁止将解析后的 r1 列表直接用于编辑后的 r2。后端对当前版本重新解析素材、复核授权、摘要及验证代次，按媒体协议另行发起渲染。此脚本不写工程、不读媒体字节或数据库。两份记录若来自同一错误映射，单凭字段相等无法发现，不能由浏览器自行构造两份记录。

拒绝退出 2，stdout 仅含 error。调用者遇到超时、非零退出、无法解析或结构不符时停止，不使用旧结果。

| 错误 | 原因 |
|---|---|
| invalidRequest / invalidImport | 请求格式或字段不合法、ID 或摘要格式错误、时长不符 |
| sourceMismatch / duplicateBinding / bindingMismatch | 源数量或集合不符、重复、两份记录错绑 |
| needsReview / invalidDecision / invalidFixture | 存在待审组、决定数量异常、基线或本地证据校验失败 |

第三轮只读联测从 architecture 的 contracts/e01.json **仅抽取 bindings 和 imports** 送入子进程，退出后对照 decision、project、resolvedClips，三者逐字段一致。另用媒体组 e01/generate.py 在本工作区 runs 下生成十段合成 MOV，重算文件摘要并用 ffprobe 核对每段 2 秒，使用临时 UUID 模拟入库 ID。倒序 imports 仍选 ajgdhi，交换两份摘要返回 bindingMismatch。未在本组运行数据库或 r2 渲染。

## E01 合成素材交接

独立实验，固定使用 3d5fba8 的 director.py，脚本会检查上述文件摘要。与 media-engine 约定的 [e01-sources.json](e01-sources.json) 单独声明十个合成源，键为原片段 ID，assetId 同名。每段 25 fps、50 帧、2 秒。此时长用于制作测试素材，公开转录本身没有时间证据，禁止将它当作真实语速或缺省时长。

从仓库根目录执行，选择尚不存在的输出目录。

```powershell
$exp = 'experiments/ai-director'
$out = "$exp/runs/e01-demo"
python "$exp/director.py" $out
python "$exp/clips.py" "$out/B1.jsonl" "$out/project.json" --manifest "$exp/e01-sources.json"
(Get-Content "$out/project.json" -Raw -Encoding utf8 | ConvertFrom-Json).clips
python -m unittest discover -s $exp -p test_clips.py -v
```

读取唯一匹配的 B1 行，按原始输入重算并核对候选及证据摘要。全部源必须有明确的整数微秒区间和时长，满足 0 ≤ inUs < outUs ≤ durationUs。只支持整段 1 倍速，startUs 从零累加已选区间长度。输出沿用 architecture afbf2e5 的 edit.project 字段，不包含导出命令或新契约。媒体组按 assetId 解析合成文件，渲染前仍须核实实际时长与帧率。

| 片段 | a | j | g | d | h | i |
|---|---:|---:|---:|---:|---:|---:|
| 工程起点（秒） | 0 | 2 | 4 | 6 | 8 | 10 |
| 输出帧区间 | [0,50) | [50,100) | [100,150) | [150,200) | [200,250) | [250,300) |

预期 12 秒共 300 帧，补充 d 在 g 后，试音 e、重录 f、废句 c 和中断 b 都不入轨。可用 test_clips.py 中的独立临时目录用例复跑拒绝路径。删去 j 的 outUs 返回 missingEvidence，把 a 的 outUs 改为 2000001 返回 invalidInterval，把前两条从 order 移入同一 review 组返回 needsReview。缺源、错绑、截短、重复候选、摘要或顺序漂移也拒绝。验证失败退出 2，不生成部分工程，不覆盖旧文件。该实验只交付完整工程，争议存在时暂停本次导出，原始 B1 结果仍可检查。

**2026-12-17 联测记录**　媒体组直接消费交接的 project.json 并反馈实际回读 12 秒、300 帧、576000 个音频采样。六段各自源帧 0–49 完整出现，四个排除段均为零帧。独立重跑 B1 文件摘要一致。本组用媒体 timeline.sequence 和 tick 复核了上表边界，复跑工程与交接文件逐字节一致。仅验证合成素材流转，未验证真实语音与剪切自然度。

## 本地 C1

仅此步骤需要额外下载。以下按本轮 Windows x64、Python 3.10 和 uv 环境复现，约 1.12 GB 权重，不请求外部推理服务。先执行上面的基线命令建立 demo 目录。一个新实验换一个 run 路径。模型推理入口固定读取仓库 eval/inputs.jsonl，模型只见逐条 brief、segments 和可选 context，不接收样例 id、评测文件、其他样例或规则输出。安装和下载结束后可断网运行。

```powershell
uv venv --python 3.10 "$run/env"
$py = "$run/env/Scripts/python.exe"
uv pip install --python $py --only-binary :all: llama-cpp-python==0.3.19 --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
$model = "$run/model.gguf"
curl.exe -fLsS -o $model https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf
if ((Get-FileHash $model).Hash -ne '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e') { throw '模型摘要不匹配' }
& $py "$exp/local.py" $model "$run/raw.jsonl"
& $py "$exp/local.py" $model "$run/rank.jsonl" --ranked
foreach ($name in 'raw','rank') {
    python "$exp/director.py" "$run/$name" --raw "$run/$name.jsonl"
    python "$ev/score.py" "$run/$name/C1.jsonl" --out "$run/$name/report.json"
}
```

prompt.txt + schema.json 是数组版。--ranked 在原提示后追加 ranked.txt，按每条输入键生成整数枚举 Schema。local.py 原样记录 response、finish、用量、耗时和输入行摘要，不读评分器。director.py 单独解析，拒绝重复键、陈旧摘要、截断、并列正名次、未知或重复 ID、遗漏与空组。无效样例写 rejected.json，候选缺行由评分器计失败，全拒时 C1.jsonl 为空。拒绝不会自动改用 B1。模型加载或推理进程异常会非零退出，保留已写行，勿将半成品当完整运行。缺失响应仍可离线复核。

runs/ 只留本机，含运行记录，禁止提交。跨机器可能因推理库、硬件和数值精度而变化。生成与评分必须分进程，留出集由评测方另行隔离。
