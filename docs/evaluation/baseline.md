# W01 / W04 · 2026-12-17 公开基线

Windows，Python 3.10.11，标准库，中文虚构文本，无外发、无媒体、无模型调用。B0 按上传顺序保留全部，B1 由 ai-director 的规则程序生成。运行时算法分支仍在开发，按脚本 SHA256 和公开输出快照固定证据。只复核了片段决策。

| 样本 | 方案 | 通过 / 待审 / 失败 | score | 无硬错 | before | 冲突召回 |
|---|---|---|---:|---|---|---|
| E01–10 | B0 | 1 / 4 / 5 | 10 | 5/10 | 5/7 | 0/1 |
| E01–10 | B1 初测 | 4 / 5 / 1 | 40 | 9/10 | 7/7 | 1/1 |
| E01–10 | B1 复测 | 5 / 5 / 0 | 50 | 10/10 | 7/7 | 1/1 |
| R01–05 | B0 | 2 / 0 / 3 | 40 | 2/5 | 4/8 | 0/1 |
| R01–05 | B1 初测 | 2 / 1 / 2 | 40 | 3/5 | 4/8 | 1/1 |
| R01–05 | B1 复测 | 4 / 1 / 0 | 80 | 5/5 | 8/8 | 1/1 |

[完整 B0 报告](../../eval/baseline.json)记录了输入与标签组合、评分器和候选摘要。B0 主集必保 16/16，应排除 0/6。E01 错序、保留撤回句、双选、夹序失败，E02 留下口误，E03 同时采用冲突数字，E04 同时保留旧值与更正，E09 保留残句。E08 通过，E05–07、E10 无画面证据。边界集 R01、R03 错序，R02 未暂停。

B1 初测主集应排除 6/6，但 E01 实际 ajgfdhi，互选和夹序均为 0/1。R01 实际 dbac，应 abcd 或 acbd。R03 实际 ab，应 ba。已反馈两组负责人。复测 E01 为 ajgdhi，互选与夹序均为 1/1，两处边界错序也已消失。E03、R02 正确暂停，数字仍待本人裁定。四个画面项目仍未评。

## 重放

生成时分别运行 python experiments/ai-director/director.py 新输出目录 --inputs 输入文件，使用本分支 eval/inputs.jsonl 与 eval/edge/inputs.jsonl。初测脚本摘要 b0319dd663fd38efcafff27e1ab90515da7a471b08af992122c5cd2b50bc054e，复测 81ebabd798447c194db3ca75942b5efe472260cbcdc535337bab9559b789e1c9。直接复评无需算法工作区。

~~~sh
python eval/score.py --b0
python eval/score.py --edge --b0
python eval/score.py eval/snapshots/B1-core.jsonl
python eval/score.py eval/snapshots/B1-edge.jsonl --edge
python eval/score.py eval/snapshots/B1-retest.jsonl --against eval/snapshots/B1-core.jsonl --strict
python eval/score.py eval/snapshots/B1-retest-edge.jsonl --edge --against eval/snapshots/B1-edge.jsonl --strict
~~~

建议保留 B1 作后续对照。样本小、定向设计、已用于修正，冲突每组仅一例，无独立抽样基础，不能推算真实通过率或显著性。C1 未在本工作区独立验证，真实字幕、耗时收益、声画和本人偏好均未测。
