# FP07 / FP12 · E01 并发与刷新复测

2026-12-17，延续 [第三轮成片验收](e01.md)。只用本地合成数据、回环服务与可销毁的 PostgreSQL。算法 78a0ae6，媒体执行器 ee9d10c，恢复契约 0b5abc7。所有任务计数均按实验库和版本分别统计。

## 后端对照

| 实验 | 897fd8a | 003ea98、c109dac |
|---|---|---|
| r1 导出持有素材锁后，另一请求编辑 r1 | 实测导出 202，编辑事务 40P01，r2 数量为 0 | 导出 202、编辑 200，r2 一份，导出仍绑定 r1 |
| 已编辑后同键传 false、0.0 或结束位置 1000000.0 | 三次均错误重放 200 | 三次 422，r2 始终一份 |
| 合法同键异体与另一标签旧基线 | 编辑同键异体被归为版本冲突 | 均 409，分别 KEY_CONFLICT 和 REVISION_CONFLICT，后者告知当前 r2 |
| 四路同键并发 | 任务去重原已生效 | 一份 r2、一个任务、一个计划 |

e01_race.py 复用 backend 的 pytest 隔离库夹具和架构组的等待点。测试仅暂停真实 check_refs 返回，查询 pg_blocking_pids 确认另一事务确实在等锁。旧版先锁素材再因外键请求版本锁，编辑则反向获取。修复后导出先取得版本共享锁。未出现实际等待也会判测试失败。此组使用占位字节，仅验事务，入队后结果数应为零。旧版 5 项失败，两个修复版本各 5 项通过。均观察到 FastAPI 的 OpenTelemetry 弃用警告。

另在 e01_backend.py 中以十份真实合成 MOV 运行四路并发提交与四个真实工作线程抢占，003ea98 与 c109dac 均复测成功。每版 epoch=1，任务、计划、成片和登记证据各一份。重试返回同一 ID，GET 为终态。登记前单源撤权仍为零结果。c109dac 的独立 HTTP 下载与登记回执也通过 downloads 复核。

## 浏览器对照

在 evaluation 的 Orca 标签页中使用前端隔离副本，调用真实回环服务。前端 7e201e8 对两种刷新都只恢复 r2 工程，未自动查询导出任务，播放器没有成片。修复版 eb9492b 与 backend c109dac 联测，复核了运行副本中 studio.tsx、e01.ts、recovery.ts、vite.config.mjs 与提交的 Git 对象一致。

| 场景 | 刷新后实际行为 |
|---|---|
| 新标签未点击导出，原标签内刷新 | r2 尚未导出和已有成片时各测一次。两次都未提交或查询任务，未加载成片，数据库前后无变化 |
| POST 已返回 202，页面尚未取得响应体 | 使用同一 export-r2 键重发一次，随后 GET 原任务并回放 |
| 已取得任务 ID，首次轮询响应尚未交给页面 | 直接 GET 该任务，无新增 POST，正常回放 |

无意图对照不注入 fetch 拦截。先上传十段、生成 r1、剪到 r2，初始查库仅 r1 一行。打开新标签，同一标签直接刷新，等 r2 工程可操作后再观察两秒。刷新前后播放器均为空，代理未记录新的任务、编辑或成片请求。首次刷新前后的数据库统计文件逐字节相同，均只有 r1。

两个中断点通过临时暂停浏览器 fetch 交付真实响应触发，刷新会清除拦截。首次丢响应试验创建 r2，已知 ID 试验复用同一键。核对代理日志、页面资源请求、播放器、摘要与后端只读统计，两个场景均恢复同一 r2 ID、11 秒、摘要 5ebd6631…。最后再用无意图新标签刷新。三次查库结果逐字节相同，均为 r1、r2 各一行，每行 epoch、结果、摘要、回执计数均为 1。

共享 poll 序列另经前端函数模拟，仅接纳索引 0、5。前端组同批 browser.json、两版浏览器抽帧、下载文件和服务端回执已按任务 ID 交叉复核，四个抽帧点逐版匹配。模拟事件不代表真实网络中出现过矛盾版本。未测跨设备接续、服务重启、长时间断网、真实用户视频和生产负载。

## 复跑

沿用 [E01 环境变量](e01.md)。pytest 显式指定路径，避免与普通单测共享模块名。切换基准时只需把 E01_BACKEND 指向相应提交的独立导出目录，勿在其他工作区切分支。

~~~powershell
$env:E01_BACKEND = (Resolve-Path $be).Path
$env:E01_CONTRACT = (Resolve-Path $contract).Path
& $bp -B -m pytest -p no:cacheprovider --import-mode=importlib -q -s --tb=short eval/e01_race.py
& $bp -B eval/e01_backend.py $be $src $contract $py "$me/worker.py"
node --experimental-strip-types eval/e01_frontend.mjs ../frontend/docs/frontend/m1/e01.ts $contract "$src/manifest.json" ../architecture/contracts/recovery.json
~~~

浏览器需独占空闲的 E01 实验环境。按 backend-import 的 E01.md 启动新临时库，前端 Vite 使用同一 Runtime 和端口配置，启动前设 FP_E01_TRACE=1。先在隔离页面上传本次十份合成文件，生成并回放 r1，剪掉开头一秒，停在 r2 未导出。以下 Port 为前端端口。每次新建并关闭自己的 Orca 标签，其他标签不要同时提交任务。脚本非零即失败。首次 none 后必须仍只有 r1，lost 之后各次的 r2 必须只有一行且 job_id 相同，registered、hashes、receipts 均为 1。

~~~powershell
& "$be/counts.ps1" -Runtime $Runtime
foreach ($mode in 'none','lost','known','none') {
    & ./eval/e01_refresh.ps1 -Port $Port -Mode $mode -Receipts "$Runtime/receipts"
    & "$be/counts.ps1" -Runtime $Runtime
}
~~~

原始记录留在本机，实验结束关闭回环服务、释放临时库。不要提交 Runtime、身份凭据、下载文件或请求日志。

## FP12 · 调度进程退出后接管

2026-12-17，评测侧固定 backend `b9cec73`、media-engine `37eabea`、ai-director `3b9d8f5` 的独立副本。用 Python 3.10.11 重新生成十份 MOV，依照 backend 的 `experiments/backend-import/E01.md` 中「故障复跑」执行 test_recovery.py。13 项通过，FastAPI 引用 OpenTelemetry 时有一条弃用警告。若未配置媒体变量，真实进程用例可能未被收集，务必核对 test_kill_and_recover 和 13 项总数。

保留该次的 FP_RECOVERY_EVIDENCE、FP_E01_SOURCES 路径和 FFmpeg 环境，在 evaluation 根目录执行以下检查。第一项参数为含 recovery.json、r2-receipt.json 和 r2.mp4 的目录，第二项为含 manifest.json 和十份 MOV 的目录。

~~~powershell
python -B eval/e01_check.py recovered $env:FP_RECOVERY_EVIDENCE $env:FP_E01_SOURCES
~~~

- 真实调度进程领取后、编码前被终止。仅将该行租约推进至过期，原任务从 running（epoch 1，seq 2）恢复至 succeeded（epoch 2，seq 5）。使用真实渲染和验证进程。独立核对六源文件摘要、授权快照、两阶段回执、成片摘要、时间戳、逐帧来源和测试音。首帧 a25，帧 25 为 j0，11 秒、275 帧、528000 采样。评测侧重跑、后端恢复样片、未中断的 c109dac 下载均为 `5ebd663181e13a9334a6beb79c0b07631d7d170f99d94de6495142df3c446f43`。
- 双竞争和取消使用真实 PostgreSQL 与受控回调。旧执行者迟到的成功或失败均未覆盖新结果，登记仅一份。撤权或取消后零登记。取消先取得锁时终态为 cancelled，登记先取得锁时为 succeeded。等待锁期间过期的失败不能写回，连续耗尽三次租约后未进入第四次渲染。
- recovered 仅验上述固定单次中断样例。两份快照由测试程序采集，实际锁等待及登记数依赖数据库用例。未模拟真实等待 90 秒、API 重启、断电、跨主机恢复或浏览器取消。临时数据库随测试结束释放。
