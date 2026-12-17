# 模型接入、中文时间对齐与费用控制

2026-12-17 调研。只执行了本地文本模型。接口与价格会变，调用前重新核对账户、目标模型、地域和账单。具体部署与供应商待定。

## 四种文本路径

| 路径 | 对接方式 | 本轮证据和取舍 |
|---|---|---|
| 本地 GGUF | [Qwen 权重](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF) + [llama-cpp-python](https://llama-cpp-python.readthedocs.io/en/latest/) 的 response_format.schema | 实际跑通，无远程推理费。枚举键值可减少漏段，仍可能整期选错。不要把这次结果外推到其他规模和量化 |
| [Codex CLI](https://developers.openai.com/codex/noninteractive/) | stdin 输入，--output-schema 约束最后答案，--json 为事件流，-o 单独接最终消息 | 已核本机 0.174.0-alpha.17 的 exec --help、版本与 ChatGPT 登录状态。未核实[额度和额外费用](https://developers.openai.com/codex/pricing/)，未发请求。开发对照用途，登录不代表服务端身份 |
| [OpenAI Responses](https://developers.openai.com/api/docs/guides/structured-outputs/) | 服务端发 input 与 text.format，使用支持严格 json_schema 的模型，拒绝、截断和无结果分开处理 | 无需模型调用工具。先核对目标模型支持的 Schema 子集、usage 与[计价单位](https://developers.openai.com/api/docs/pricing/)。未联调 |
| [Gemini 结构化输出](https://ai.google.dev/gemini-api/docs/structured-output) | 通过对应 SDK 的 JSON 输出配置传 MIME 类型与 Schema，适配返回内容、结束原因与用量 | 同一份最小字段定义逐供应商做兼容性验证。未验证额度、区域、数据处理或实际质量 |

CLI 待验证命令形态如下，不在默认脚本内。仅在预算明确后用隔离账户、无仓库挂载的临时目录，关闭工具、插件、MCP 和额外指令来源，核对实际请求上下文。只放提示、一条去样例 ID 的公开输入与 Schema。只读沙箱限制写入，不能证明无法读取答案。不能保证隔离就不纳入盲测。

```text
codex exec --ignore-user-config --ephemeral --skip-git-repo-check --sandbox read-only --json --output-schema schema.json -o answer.json -
```

只处理最后一条答案，检查退出码、终态、响应摘要、用量与内容。模型输出一律不作为命令执行。CLI 可能有多轮内部请求，不能以进程次数推断计费次数。远程 API 由受控适配器独占凭据，不给决策模型文件、网络或数据库访问权。

## 预算与未知结果

本轮每期只请求一次，无隐式重试。长输入先做本地切句、去除不需要的上下文和重复传输，保留原话证据表。对超过上下文的期次按话题分块，边界携带前后句和跨块冲突索引，最后只排序引用。各块与汇总单独记账，超限则返回规则建议或等待，不静默截尾。缓存按账号、授权、输入摘要、模型、提示、参数和 Schema 隔离，撤权后禁止复用。

按计价版本记录未缓存输入、缓存输入、输出和其他计费项。每百万 token 单价分别为 I、C、O 时，费用为 (未缓存输入×I + 缓存输入×C + 输出×O) / 1000000，再加按音频、图片或工具计费的部分。不同币种分列。远程供应商应使用自己的分词与实际用量，不能直接套用本地数字。每成片分钟成本仅在有有效成片时长时计算。

与 backend 256e282 对齐的预期流程如下，尚未实现线上账务。

1. 按 root_job 与逻辑步骤绑定 request_hash，不随重试或 epoch 换键。核验允许外发的数据、授权有效期、动作与锁。不能确定费用上界就不自动发。原子预留满足 spent + held + 本次上界 ≤ cap。
2. 发送前持久化 dispatching，复查撤权、取消和租约，适配器独占发送权，禁用不明结果的 SDK 自动重试。保存供应商流水和可用的幂等键。
3. 超时、取消或进程崩溃后结果不明则 unknown，保留预留并暂停，普通恢复不能绕开。独立对账器按流水查询，已完成则取回并重新验证版本。确定未执行且旧发送者隔离后才可再发。无法查询交人工，不自动重发。
4. 已扣费但输出无效仍记实付。重复回执只能结算一次。确认未发出或零费用才能释放，超预留冻结后续付费。迟到结果不能覆盖新版本。

## 本地普通话识别候选

- [FunASR](https://github.com/modelscope/FunASR) 先试中文离线 Paraformer、VAD 与标点组合，核实所选权重实际返回的 token 或段时间、许可和热词行为。保留标点恢复前的原文与索引映射。
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 用 word_timestamps=True 做独立对照，分别测 CPU int8 与可用 GPU 配置。中文词界未必等于字界，不能把整段均分到字。
- 由 media-engine 提供解码采样率、首音频 PTS、原片映射和分块偏移。局部时间先映射回原采样坐标，再按实际时间基转整数微秒，保留 [inUs,outUs)。重叠块按时间和字序消重，检查负时间、错位、越界、断词、重叠与无声段。VAD 只提供候选停顿，不能独立授权删除。
- 用同一授权录音比较字错、专名和数字错误、否定词漏识、匹配边界绝对误差中位数与 P95、峰值资源和实时率。口音、中英混说、呼吸、笑声、重录分别回听。缺词级证据时只保留可验证的整句，禁止猜切点。本轮只有文本，未运行 ASR、合成声音或上传私人素材。
