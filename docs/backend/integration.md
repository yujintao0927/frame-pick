# 联调提案与交接清单

[返回评审](README.md) · 共享模型由 architecture 统一。此处仅描述后端需要的输入输出。所有 ID 为合成示例，摘要以引用代替。M1 建议由可信 worker 启动受限子进程，stdin 一条 JSON 请求，stdout 每行一个 JSON 事件，stderr 仅提取白名单诊断。单次退出前只允许一条成功或失败终态，异常退出、缺终态、版本不支持和越界输出都视为失败。退出码与终态必须一致。

## media-engine

调度层将输入引用解析成只读挂载，把输出限制在本次尝试目录。示例依次为固定版本导出请求、进度、结果。生产清单需提供可校验的实际摘要，绑定快照、原件、字体和引擎版本。

```json
{"protocol":1,"jobId":"j2","attempt":1,"epoch":3,"stage":"render","revision":"r2","planId":"plan2","profileRef":"wide-v1","inputs":[{"assetId":"A","ref":"inA","digestRef":"dA"},{"assetId":"B","ref":"inB","digestRef":"dB"}],"limits":{"timeoutSec":600,"outputBytes":100000000}}
```
```json
{"jobId":"j2","epoch":3,"type":"progress","stage":"render","done":32,"total":null,"unit":"frames"}
```
```json
{"jobId":"j2","epoch":3,"type":"result","outputRef":"video1","digestRef":"dOut","durationUs":8000000,"engineVersion":"demo1","warnings":[]}
```

后端重算摘要并另调 verify 检查实际解码、轨道、时长、音画和目标规格。退出成功不能替代验收。失败返回 code、stage、retryable、可选源区间。取消先发终止信号，宽限后清理进程组。需确认 probe 的流时间基、首 PTS、旋转、VFR 索引，代理映射、无音轨策略、验收容差、进度单位和可复用检查点。示例限额仅供模拟。

## ai-director

输入固定基线、获准证据、锁定范围、本期意图、可用动作和预算引用。外部请求由服务端计费适配器代发，模型无文件、数据库或付款权限。以下为 [AI 示例](../08-ai.md) 的封装提案。

```json
{"runId":"run1","baseRevision":"r1","evidenceRefs":["B:sentence-03"],"lockedIds":["note"],"intent":"补充步骤提示","allowedActions":["addOverlay"],"budgetRef":"budget1"}
```
```json
{"runId":"run1","planId":"p1","baseRevision":"r1","evidenceRefs":["B:sentence-03"],"actions":[{"action":"addOverlay","target":{"clipId":"b","sourceUs":2000000},"component":{"kind":"list","items":["准备","投递"],"durationUs":2000000}}],"reason":"原句列出两个阶段","alternatives":[],"review":true,"fallback":"keepSpeaker"}
```

先核对来源、语义证据、范围、阅读空间、锁、授权及费用，再把 addOverlay 转成候选 setOverlay。与锁定图层冲突则不自动应用。证据不足保留真人或交本人选择。需确认初版选段、局部重做的动作子集、疑点结构、用量单位、调用流水、查询及幂等能力。缺外发授权时用本地固定样例验证，绝不推断订阅可抵扣。

## 下一轮分工与验收

| 对接方 | 需确认或执行 | 验收证据 |
|---|---|---|
| main / architecture | 冻结 A1 命令与回执、错误码、预览及版本兼容策略，决定技术栈 | 同一组正反样例在两端一致，保留 07 旧工程 |
| frontend | 按 main 协调采用 [异步完成](api.md)，确认 uploadState、顶层 assetId、重试换 jobId、续传摘要及 SSE 回退 | T01 十段乱序、同名、重复、坏片和断线；关页重选只补缺块，202 后可离页，只有 ready 可选 |
| backend | 选型通过后先做认证、隔离存储、导入与假 worker，再接真实探测；接着实现保存、导出和费用故障注入 | T06–07 两标签页及 AI 晚到，9 秒变 8 秒、提示 6 秒变 5 秒、恢复 r3；T12 杀进程、重复提交和取消竞争只见一个有效结果 |
| media-engine | W03 后提供授权样片的探测、代理、编译和解码报告 | T04、08 横竖版固定 r2 导出，磁盘满或校验失败保留旧成片 |
| ai-director | W04 提供无模型基线、候选与失败回执 | T02–03 来源可追溯，T11 恶意字幕、撤权、超额无越权发送，超时保持待对账 |
| 后续质量回归 | 画面、私库与记忆随 M3、M4 接入 | T05、09、10 验证替换、跨账号隔离、撤回及遗忘，当前未测 |

**依赖与阻塞**　本轮文档和临时库实验无需真实连接。正式建项等架构决策，真实 W06 联调依赖 W03–05、授权样片及目标设备。容量实验前向本人核实系统、CPU/GPU、内存、可用盘、带宽与访问范围；接入数据库前取得明确库名、连接方式和受控服务身份；外发前确认允许的数据、提供方与单期预算。无生产配置、部署或合并操作。
