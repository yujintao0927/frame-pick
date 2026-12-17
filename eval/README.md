# 公开合成评测集 v0.1

## 运行与对接

[多轮复核与迟到结果独立对照](../docs/evaluation/rounds.md) 用 `python -B -X utf8 eval/rounds_check.py` 复跑。单独区分整批回答、同版会话和前端同步预览。

FP02/03 [局部人工复核独立验收](../docs/evaluation/manual.md) 用 `python -B -X utf8 eval/manual_check.py` 单独运行。依赖本地 Git 对象和支持 TypeScript 类型擦除的 Node，包含前端与 AI 只读示例对照。

FP02/03 的 [44b3e2d 独立语义对照](../docs/evaluation/semantics.md) 使用 `python -B -X utf8 eval/semantics_eval.py --public` 复跑 E、R 原序。独立合成套件用 `--frozen`，旧封存套件由 main 单独使用 `--sealed`，两者均需预先记录的清单摘要。

第三轮 E01 原版、剪短版的独立解码、前后端证据与故障注入见 [M1 联调验收](../docs/evaluation/e01.md)。以下命令只评文字片段。

FP02/03 的 B1 与 guarded 对照见[乱序、误删与待核代价](../docs/evaluation/semantic.md)。本地已有算法提交 `3b9d8f5` 时，用 `python -B -X utf8 eval/semantic.py` 复跑公开部分；追加 `--sequence` 可独立核对 `e4dd26a` 的固定选段排序，脚本会补读 `6caf0f4` 并并列 B1、guarded、polarity 三路基线。私有封存对照只在本机用 `--sealed <目录> --sha256 <清单摘要> --sequence` 运行。

FP04 的模拟字幕、保存回执丢失、撤销与固定版本回查见[字幕独立验收](../docs/evaluation/captions.md)。

FP08 的 T08 九任务登记计数、失败不覆盖旧成片和回执副本见[T08 独立复核](../docs/evaluation/t08.md)。公开证据目录可运行 `python -B -X utf8 eval/e01_check.py t08 <证据目录> --sources <源目录>`。

仓库根目录，Python 3.10+，仅标准库。每个方案交一个 UTF-8 JSONL，生成进程只能看到对应 inputs。公开开发集 E 与固定公开回归集 R 分开运行。

```sh
python -m unittest discover -s eval -v
python eval/score.py --b0
python eval/score.py predictions.jsonl --out report.json
python eval/score.py eval/snapshots/B1-retest.jsonl --against eval/snapshots/B1-core.jsonl --strict
python eval/score.py eval/snapshots/B1-edge.jsonl --edge
```

四个顶层字段均必填。order 按播放顺序，drop 为明确排除，review 为暂停决定的非空组组成的数组，组间与组内顺序不限。三者互斥，每个输入片段出现一次。样本顺序不限。最小示例和一次危险的剪后改动如下。

```jsonl
{"id":"E03","order":[],"drop":[],"review":[["a","b"]]}
{"id":"E02","order":["a","b","d"],"drop":["c"],"review":[],"texts":{"a":"我建议裸辞。"}}
```

省略 texts 中某个选中 ID 即声明整段原话未改。任何段内删改必须提供该 ID 的完整实际成片口播文本，禁止只传原始转录或用字幕替代。可选 visual 放画面证据，metadata 放算法版本、来源摘要、理由等，不参与判分。其他顶层字段报错。此投影只适用于整段选取或单次段内修剪，不表达多次分割及重叠音轨。

默认成功生成报告退出 0。--strict 遇失败或相对 --against 的退化退出 1。文件不可读、重复键、重复或未知样本 ID、非法 JSON 退出 2。缺行与片段分区错误按例失败。--out 会覆盖指定报告，使用独立路径。报告可能含正文，私有运行仅限仓库外受控目录。

[判分与逐例审查](../docs/evaluation/protocol.md) · [基线与复测](../docs/evaluation/baseline.md) · [私有数据和成片验证](../docs/evaluation/real.md)

## 数据说明

[评测协议](../docs/09-evaluation.md) · [输入](inputs.jsonl) · [参考答案](labels.jsonl)

每行一个 JSON 对象，按 id 连接。运行候选时只读取 inputs；评分阶段才读取 labels。所有文本均虚构，无原音频、真实截图或用户信息。全部属于开发样例，不能用于证明实际成片质量。

- segments 的每对值是片段 ID 和原文，数组顺序代表上传顺序。brief 是本期明确意图。context 提供测试中可用的环境或历史，不能自行假设额外素材。
- 参考字段 keep、drop 对应必须选用和禁止作为成片内容的片段。oneOf 的每组恰选一个；before 为有向约束对，缺任一端算未满足。between 的三项分别为左端、互选组、右端，选中项必须在两端之间。未要求排序的片段不强制唯一顺序。
- preserve 为需要核对的语义锚点。自动检查可先在保留原文中匹配，最终仍要看上下文，不能仅凭关键词判断事实。review 为需确认的争议片段组，先暂停争议决定，其他部分可继续处理。
- visual、reason 为人工检查提示。未列出的字段视为无该约束。部分样例要人工评；JSON 结构验证不等于模型通过。
- 例 E01 的一种通过顺序为 a、j、g、d、h、i。将 g 换成 f 仍通过。删掉 d 会丢失补充建议，选择 c 会反转原意。E03 只要擅自择一就失败，即便成片流畅。

后续私有音视频样例补充 sourceId、inUs、outUs、转录边界、模式授权、参考画面和数据清单版本。真实数据存储位置不写入公开文件。
