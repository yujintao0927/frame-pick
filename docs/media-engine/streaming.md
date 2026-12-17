# M1 十段合成回归

后续的[非零原点与错位裁剪实验](offsets.md)单独验证 VFR 帧间切点、首帧等待、静音和音画拼接。这里的十段回归仍保持零起点。

沿用 architecture afbf2e5 的时间归属，按 [第一轮环境](../../experiments/media-engine/README.md) 配好 Python 与 FFmpeg，在根目录运行 `& $py -B experiments/media-engine/test_streaming.py`。仅短档可运行同目录 streaming.py。每档在系统临时目录独立生成 inputs.txt、索引、媒体与 receipts.json，日志开头打印目录。可在查看后删除对应临时目录。本实验无网络、字体、数据库或真实素材依赖。

## 验收步骤和结果

1. 先十段 1.96/2.04 秒交替，再十段 11.96/12.04 秒交替。testsrc2 色相及正弦波频率按序变化。输入 MOV、320×180、H.264 25 fps、PCM 单声道 48 kHz，共同原点 0，全部为 [0,durationUs)。逐条 probe，严格解码并把源 PTS 与 SHA-256 行写到磁盘。
2. 生成 160×90 无声代理，每三帧保留一帧。逐个比较代理实际 PTS 序列，每段在末尾附近选一个代理没有的帧，取其前 17 ms 发起精看。依源索引取不早于请求的首个 PTS，原件 seek 后保留时间戳并筛帧，原始像素与顺序解码哈希逐项相同。两档各 10/10 匹配。短档首例请求 1.743 秒，前一代理帧 1.680 秒，原件命中 22528/12800 即 1.760 秒。
3. 先放入已验收的旧成片。编码有进度且文件超过 1024 字节后终止 FFmpeg，等待非零退出并隔离部分文件。两档分别留下 8465、12594 字节，旧文件摘要不变。重新校验十份输入摘要，换文件从头重跑。未做断点续编或跨进程租约。
4. 快速启动 MP4 截半后仍有双流，分别读到 244、1470 帧即严格解码失败。另将正确计划延长 40000 微秒，文件可以完整解码，仍因少一帧及 1920 个采样被拒绝。两种失败均走同一验收入口并检查旧摘要不变。正确计划通过后同目录 os.replace，回读新摘要。仅限本机文件替换，未接线上发布。
5. FFmpeg 使用 -xerror、passthrough 和 demux 视频时间基，将解码的 rawvideo 与 PCM 转为 framehash，Python 逐行核对 PTS、视频帧长、字节数与音频连续性，末尾同时要求进程成功、帧数和采样数分别等于绝对边界 ceil 之差。两档起点均为零，未使用整帧宽容差。输入索引按行写出，代理时间列表只保留单个短源。此方法未覆盖通用 VFR 输出、非零原点与未知 AAC 填充。

| 指标 | 20 秒 | 120 秒 |
|---|---:|---:|
| 输出帧 / 采样 | 500 / 960000 | 3000 / 5760000 |
| 重跑编码 / 独立验收（秒） | 0.226 / 0.278 | 1.140 / 0.923 |
| 成片字节 | 690762 | 4338075 |
| 采样峰值 RSS（MiB） | 84.17 | 85.90 |
| 临时目录峰值（字节） | 3851512 | 23527504 |
| 原件精看耗时范围（毫秒） | 61.3–97.5 | 59.0–96.7 |

同第一轮 i9-13900HX、FFmpeg 9.1，单次串行，未清缓存。约每 20 ms 汇总 Python 和直接子进程 RSS 及目录文件逻辑长度，含故障副本，不含最后写入的回执。可能漏短峰、重复计共享页。精看含进程启动与帧哈希，不含索引查找。验收含探测、摘要及替换。时长增加六倍，观测内存仅增加约 1.7 MiB，磁盘随时长增加。低分辨率测试不能外推高清服务器容量。

## 给 backend 的回执

receipts.json 是本地实验记录，字段可映射到 256e282 的事件封套。probe 数组每项包含 assetId、digest、probeVersion、origin、durationUs、streams、indexRef 和 exact。每流含 streamId、type、codec、firstPts、timeBase、durationTicks 和对应规格。indexRef 是本地只读索引文件名，正式联调须由可信调度器转换成授权引用。verify 含 stage、type、durationUs、frames、samples、digest、warnings。failure 和 wrongPlan 含 stage=verify、type=failed、code、retryable=false，分别为 DECODE_FAILED、TIMELINE_MISMATCH。取消单列 cancelled，重试需新尝试。未实现 JSONL 进程协议、鉴权、任务状态或自动重试。
