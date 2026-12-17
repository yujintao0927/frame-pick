# M1 合成媒体 JSONL 子进程

对应 backend 256e282 的 integration.md。仅使用可信本机合成文件。复用 [十段回归](streaming.md) 的探测、SHA-256 和严格解码，子进程不调用本地替换演示。后端拥有租约、授权、重试与发布权。

## 启动与验收

使用 [隔离环境](../../experiments/media-engine/README.md)，在仓库根运行 `& $py -B experiments/media-engine/test_worker.py`。测试自动建临时目录、生成单源并启动真实进程，覆盖 probe、单段及多段 render、正确 verify、截半、计划多一帧、越界引用、旧目录、摘要错误和输出超限。

可信调度器运行 `python -B experiments/media-engine/worker.py --inputs <只读目录> --attempt <当前尝试的独占空目录>`。每次一个新进程。传一行 UTF-8 JSON（至多 65536 字节）后关闭 stdin。只解析 stdout JSONL，stderr 不向客户端转发。合法请求回显 jobId、epoch、stage，终态按输入顺序返回 assetIds。进度仅发起始事件。唯一 result 对应退出 0，failed 对应退出 1。强制终止可能无终态，调用方按取消或中断处理并清理进程树。

- 本轮只接 synthetic-180p25。probe、render 输入为 MOV 的 H.264 320×180、SAR 1:1、25 fps、首 PTS 0、无旋转、48 kHz 单声道 PCM s16le。probe 限单源，仅描述头信息。render 按 inputs 顺序连接 1–10 个片段，生成尝试目录内的 video.mp4，H.264/AAC。带图层、变速、间隙或重叠的工程不能直接传入。
- 第三轮沿用 protocol 1。engineVersion 为 synthetic-2 时，render.inputs 每项可增整数 inUs 和 outUs，两项同时省略取整段，否则必须成对、左闭右开、在源内且对齐 40000 微秒。拒绝空段、负值、布尔值、越界和非帧边界，返回 INVALID_INTERVAL。旧版 synthetic-1 会忽略区间，剪短任务须固定新版执行器。后端按工程顺序解析实际授权 assetId 与摘要，startUs 由连续拼接决定。完整请求和对应文件见 [E01 联调](../../experiments/media-engine/e01/README.md)。
- ref 为只读目录内的单个文件名，首位字母或数字，后续可有点、下划线、短横线，最长 96 个 ASCII 字符。digestRef 为文件 SHA-256 小写十六进制。epoch、attempt、timeoutSec、outputBytes 为正整数。profile 不符须重新配置，不自动变换。
- verify 用渲染尝试目录作为只读输入，另建空目录。传单个 rendered 文件及**计划**时长。后端重算摘要并比对版本、租约和终态，确认独立 verify 成功后才可发布。拒绝、超时或无终态时隔离整个尝试目录。
- 这是实验协议。timeoutSec 约束媒体命令，哈希及进程启动等仍需外层总时限。FFmpeg -fs 可能在封装收尾时短暂超过上限，结束后拒绝超限成片。硬盘配额、只读挂载、禁网、进程树和 CPU/内存隔离仍由调度环境提供。未验证任意上传文件的安全性。当前错误均不在媒体侧自动重试。

## 第一版整段回执示例

使用 [E01](../../experiments/media-engine/e01/README.md) 生成的六段按 a j g d h i 排列。直接通过子进程渲染，独立解码得到相同顺序，每段源帧 0–49。首次探测发现 RGB 管道生成的源缺少 SAR，已在生成端显式写入 1:1。以下摘要对应本次输出，复跑应使用本次 render 实际值。

```json
{"jobId":"j2","epoch":3,"stage":"render","type":"result","assetIds":["a","j","g","d","h","i"],"engineVersion":"synthetic-1","warnings":[],"outputRef":"video.mp4","digestRef":"8b30a097101a963b8b2a11beb51221c63802f4625030cb565f41b7aad665b076","durationUs":12000000}
```

交给独立 verify 的请求如下。

```json
{"protocol":1,"jobId":"j2","attempt":1,"epoch":3,"stage":"verify","revision":"r1","planId":"e01","profileRef":"synthetic-180p25","inputs":[{"assetId":"rendered","ref":"video.mp4","digestRef":"8b30a097101a963b8b2a11beb51221c63802f4625030cb565f41b7aad665b076"}],"durationUs":12000000,"limits":{"timeoutSec":30,"outputBytes":1000000}}
```

成功事件流如下。

```jsonl
{"jobId":"j2","epoch":3,"stage":"verify","type":"progress","done":0,"total":null,"unit":"frames"}
{"jobId":"j2","epoch":3,"stage":"verify","type":"result","assetIds":["rendered"],"engineVersion":"synthetic-1","warnings":[],"durationUs":12000000,"frames":300,"samples":576000,"digestRef":"8b30a097101a963b8b2a11beb51221c63802f4625030cb565f41b7aad665b076"}
```

仅改 durationUs 为 12040000，失败终态如下。

```json
{"jobId":"j2","epoch":3,"stage":"verify","type":"failed","assetIds":["rendered"],"code":"TIMELINE_MISMATCH","retryable":false}
```

其他已测失败包括 DECODE_FAILED、INVALID_REF、INVALID_ATTEMPT、DIGEST_MISMATCH、OUTPUT_LIMIT。验收拒绝损坏产物后保留上次有效成片，避免盲目重试同一错误计划。
