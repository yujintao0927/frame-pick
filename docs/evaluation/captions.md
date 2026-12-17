# FP04 · E01 字幕预览、保存和撤销的独立验收

2026-12-17。固定前端 c9b1181（本地纠错）、967a9c8（保存与历史），媒体 37eabea，架构 05452a8 及 4f1f8c2，后端 0d54fa1，算法 3b9d8f5。两个隔离实例均用新生成的十段合成源，PostgreSQL 在检查后释放。字幕为手填的模拟词时，声音是测试音。

**结论**　浏览器收到保存成功的网络响应后，即使应用还没读到回执就刷新，也能从服务端恢复 r3。撤销追加 r4，r3 仍可读。只有 r1、r2 两个原始无字幕导出。r3、r4 只有显示快照，未生成新成片。

## 核对结果

- 用 967a9c8 实连浏览器取得的两份底片和独立 HTTP 固定工程，在 37eabea 执行 test_captions.py。五套计划共 39 个可见字幕实例。按片段、转录和有序词号重算区间，两端向上取整到 25 fps，核对共享样例、分行和媒体试渲染报告中的预览与导出像素区间。离线叠字样片不进入服务端。
- 逐项检查 c9b1181 正常与恢复两轮记录及本次独立浏览器记录。每轮 r1 有 29 个、r2 有 36 个定位观测，包含重复帧，合计 195 次。三轮均符合底片条码、文稿、字幕和换行预期。常规 r2 从第 0 帧显示“简历”，跨切点时第 0–2 帧空白，第 3 帧开始显示。原 PDF 句从 [204,248) 移至 [179,223)，纠错前后时间不变，保留 PDF 两侧空格。本地操作未增加 API 请求。历史恢复那轮仅有浏览器记录，另两轮有 MP4 可独立解码。
- 两个版本的下载均按 [E01](e01.md) 检查每帧来源、PTS 和测试音。r2 为 11 秒、275 帧，48 kHz 单声道浮点 PCM 共 528000 采样，SHA-256 为 `97e7584146a75556d8deef152e35cecc256e3dcc3c2ee0a01a5e2c461616ba3e`。浏览器、媒体报告、独立解码一致。服务端记录的三次回读均指向同一 r2 底片。
- 后端定向 13 项通过，含并发、错绑、撤权和截断，FastAPI 引入 OpenTelemetry 有一条弃用警告。独立 HTTP 复跑与后端给出的两套记录均逐字段核对八步、四个版本、两个拒绝和登记统计。保存、撤销同键重放都返回原回执。新键旧基线返回 409 REVISION_CONFLICT 并给出当前版本，同键异体为 409 KEY_CONFLICT。r4 后重放保存仍收到 r3 回执，head 保持 r4。
- 另一个新库用 Orca 实连。提交前只改本地草稿，服务端仍在 r2。拦住真实 200 对应用的交付后刷新，页面恢复为 r3“文件”，原话仍为“文牛”。撤销及再刷新保持 r4“文牛”。回查 r2、r3 均不覆盖 r4。保存前、撤销前各注入错误实例、过期转录及词序错乱，六次均为 422 且 head 不变。另复查前端单页与双页证据，双页中迟到的 r3 回执未覆盖 r4。
- r3、r4 均无播放器、下载或导出入口。两次主动请求导出均为 422 INVALID_EXPORT，没有 jobId 或 artifactId。r4 后复读 r1、r2 的 X-Revision 和文件字节与各自原版相同。只读查库 r1、r2 各一个任务、一份结果、一份摘要和一份回执。

## 复跑

使用上述固定版本的并列工作区。Python 3.10+ 标准库，FFmpeg 与 ffprobe 9.1 在 PATH 中，媒体和后端依赖按各自 E01.md 或 README 配置。只用新临时库及回环 Vite，开启 FP_E01_TRACE=1。变量 contracts 为架构 contracts 目录，ui 为前端 docs/frontend/m1，be 为后端 experiments/backend-import。文件和命令在 evaluation 根目录执行。

1. 按后端 E01.md 中 FP04 一节，指定 FP_CAPTION_HISTORY，运行 test_caption_history.py，再用 exercise.py 带 --caption-history 驱动新库并保存 counts.csv 至同一证据目录。第二个库留给浏览器。
2. 按前端 E01.md 启动第二个库及 Vite。用默认 smoke 保存 r2 播放页，**不加 -History**。page 取命令输出的 Orca tab ID。脚本仅在已确认该实验页面和全新数据时运行，会写入保存和撤销命令。完成后关闭本次标签，按启动说明退出临时服务。

~~~powershell
& "$ui/smoke.ps1" -Runtime $runtime -Port $port -Output $browser
python -B eval/e01_caption_browser.py $page $port $contracts $browser
& "$be/counts.ps1" -Runtime $runtime
~~~

3. 按媒体 docs/media-engine/captions.md 以 r1、r2 的 project.json 和 render/video.mp4 生成 report.json。media 指向该文件，browser 为含两份 *-captions.json 的目录，http 为第一步的证据目录。两类证据可分开核对，也可各传多个目录。浏览器脚本另输出 lost-save.jsonl，仅留本机。

~~~powershell
python -B eval/e01_captions.py $contracts --media $media --preview $browser --history $http
python -B -X utf8 -m unittest discover -s eval
~~~

本次未验证真人转录、任意字幕编辑、通用撤销、实际断网或跨设备恢复。媒体整体像素匹配和帧边界也不能证明每个标点都渲染正确，逐字形缺失须另验。
