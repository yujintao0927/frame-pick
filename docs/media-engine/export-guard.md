# T08 · 写入失败、中止和重新导出

**五个故障场景均未交付成片。** 应用层限额、目标已存在、编码器中止、worker 中止、验收前输出被截短，均由真实后端调用方拒绝。每次尝试前后，已有 r1 文件的 SHA-256 保持一致。新任务在空目录重做 r2，独立解码通过。全程只操作隔离的本地合成数据。

## 复跑

按[媒体环境](../../experiments/media-engine/README.md)和 [E01 第三轮](../../experiments/media-engine/e01/README.md)准备 `$py` 和 `$work`。这里传入含 sources 和 evidence 的工作目录。后端只需可导入 FastAPI 和 psycopg，版本见 backend 0d54fa1 的 experiments/backend-import/requirements.txt。实测两个环境均为 Windows Python 3.10.11，FFmpeg/ffprobe 9.1，psutil 7.2.2。无需启动服务、Docker 或数据库。

以下示例在 media-engine 根目录运行。令 `$backendPy` 指向已备好的同版本后端虚拟环境 Python。只在当前进程临时借用其依赖，不改机器配置。若媒体隔离环境已有这两个依赖，可直接运行 try 块中的实验命令。

```powershell
$code = Join-Path $env:TEMP ("fp-caller-" + [guid]::NewGuid())
git -C ../backend archive --format=zip "--output=$code.zip" 0d54fa1 experiments/backend-import/processing.py experiments/backend-import/projects.py experiments/backend-import/service.py
Expand-Archive -LiteralPath "$code.zip" -DestinationPath $code
$prev = $env:PYTHONPATH
try {
    $env:PYTHONPATH = & $backendPy -B -c "import sysconfig; print(sysconfig.get_path('purelib'))"
    & $py -B experiments/media-engine/test_export_guard.py "$work" "$code/experiments/backend-import"
} finally {
    $env:PYTHONPATH = $prev
}
```

只传可信的本机后端源码。脚本要求 -B 且断言开启。第一次输出是独立临时证据目录。退出码 0 表示预期拒绝、旧文件保护、清理和新成片解码均通过。目录中有 report.json、各场景请求与原始事件、旧片副本、独立压力源、隔离诊断用残片和重试成片。本次共约 3.63 MB。均不进 Git。

## 与现有用例的分工

- [worker 回归](../../experiments/media-engine/test_worker.py)已有单源 100 字节上限、非空目录和截断后验收。[流式回归](streaming.md)已在直接编码时终止 FFmpeg，验证旧文件后再做本地替换。backend 的 test_recovery.py 覆盖领取后、媒体处理开始前的中断及租约恢复。
- [本轮脚本](../../experiments/media-engine/test_export_guard.py)直接调用 backend 的 projects.select_worker、processing.render_verified 和 invoke。按区间执行路径核验 worker.py、run.py、streaming.py、timeline.py 四份指纹，在临时副本执行 synthetic-2、protocol 1。后端仍负责构建请求、校验事件、计算摘要、调用 verify 及回收尝试目录。
- 观察器只在本次测试进程内包住调用方启动子进程的步骤，记录真实退出码、原始 stdout 和清理前目录内容。需要中止或制造同名冲突时，用 Popen 读到真实 progress 后再操作。不伪造回执。进程检查限定在本次 Popen 的后代，核对临时 worker 路径、工作目录和目标参数。未搜索或终止其他任务。
- 每个案例使用独立 jobId 和 planId，attempt 与 epoch 均为 1。五个案例使用 r2 的六个合成输入，顺序 ajgdhi，a 从源第 25 帧开始。另一个为独立的 24 秒压力源，以便在编码期间观察到文件头以外的写入。所有案例的输入目录内容在调用前后比对摘要。

## 失败证据

| 目录 | 受控条件和实测 | 子进程终态与退出码 | 后端调用方 |
|---|---|---|---|
| quota | 将 outputBytes 设为 65536。FFmpeg 使用 -fs，worker 最终检查后删除超限输出 | render failed · OUTPUT_LIMIT · 1 | MEDIA_FAILED |
| occupied | 空目录检查通过后，以独占创建方式写入同名 27 字节哨兵。FFmpeg 禁止覆盖，哨兵不变 | render failed · RENDER_FAILED · 1 | MEDIA_FAILED |
| encoder | 压力片写出至少 64 KiB 后只终止本次 FFmpeg。留下 262192 字节 | render failed · RENDER_FAILED · 1 | MEDIA_FAILED |
| interrupted | 观察到 r2 文件头后终止本次 worker 与编码器。留下 48 字节 | 仅 progress，无终态，本机退出 15 | MISSING_OR_WRONG_RESULT |
| changed | render 返回成功且调用方核对摘要后，在 before_verify 钩子中将本次文件从 156346 截至 78173 字节 | render result · 0，随后 verify failed · DIGEST_MISMATCH · 1 | MEDIA_FAILED |
| retry | 恢复 10000000 字节上限，使用新任务、新空目录完整导出 r2 | render 和 verify 均 result · 0 | 返回 156346 字节和匹配的两份回执 |

有 failed 终态时均为 retryable=false，未返回可用输出引用。强停没有 failed 事件，调用方必须检查进程退出及终态，不能把缺失回执当作用户主动取消。强停的数值退出码、首个可见写入和残片长度会随平台、编码库及调度改变。脚本检查真实写入门槛、非零退出和拒绝原因。没有观察到活跃编码器及足够数据时会失败。

**隔离残片的诊断**。encoder 和 interrupted 的失败请求均未进入正常 verify。测试在后端临时目录清理前将残片复制到各自的 quarantine，重算残片自身 SHA-256，另用 diagnostic 开头的 jobId 独立调用 verify。两份都得到 DECODE_FAILED、退出 1。该结果与 changed 的摘要不匹配分属两种拒绝路径。report.json 的 diagnosticVerify 与对应目录的 verify.events.jsonl 可复核。

## 旧片保护与重新导出

六个尝试根目录互不重复。每次 render、verify 都从空目录启动，verify 只读本次 render 的文件。退出后核对后端管理的临时目录和执行器副本均已移除。诊断副本由实验持有，不参与重试。唯一通过验收的新文件单独保存为 retry/accepted-r2.mp4。

旧片 previous-r1.mp4 来自 E01 已验收 r1，与原 verify 回执核对。每轮记录 oldBefore 和 oldAfter，重试进入 verify 前再次检查，最后读回旧片和原有证据。另用 FFmpeg 严格解码、逐帧读顶部十位条码、每 100 毫秒核对测试音主频，不依赖 worker 的统计结果。

| 成片 | 来源帧与音频 | 本机文件 SHA-256 |
|---|---|---|
| 原有 r1 | a0 到 i49，300 帧，576000 采样，120 个频率窗口 | `8b30a097101a963b8b2a11beb51221c63802f4625030cb565f41b7aad665b076` |
| 新任务 r2 | a25 到 i49，第 25 帧切到 j0，275 帧，528000 采样，110 个频率窗口 | `5ebd663181e13a9334a6beb79c0b07631d7d170f99d94de6495142df3c446f43` |

固定后端源码连续复跑两次，两份完整成片各自的文件和 PCM 摘要一致。重试模拟新导出请求，不会自动重试失败任务。已验证的是本地文件与实际媒体调用边界，未执行数据库登记、授权、HTTP 取消、并发编辑或租约抢占。

**空间与进程边界**。限额只模拟容量不足，FFmpeg 有可能在封装尾部超过 -fs。写入冲突是真实拒绝覆盖，未制造操作系统 ENOSPC、真实磁盘满或断电。进程中止由实验主动施加，调用方仍存活并负责清理。未证明调用方本身突然退出时能回收孤儿进程和临时目录。生产环境仍需独立的容量和进程树管理。
