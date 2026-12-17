# M1 跨端契约样例

FP02/03 的[只读选择与回听](../docs/architecture/source-context.md)分开核对 E02/E03 整句引用和 E01 授权实例。运行 `python -B contracts/source_context_test.py` 可离线验证定位边界。跨组复跑另需指定版本的实验代码和已有合成证据。

FP04/08 的[离线试渲染](caption-trial.json)和 [50 个反例](caption-trial-reject.json)区分无字幕底片、目标版本、配置、回执及下载。下方命令只检查数据。[复跑说明](../docs/architecture/caption-trial.md)另附三版独立编码、漏字实验与[只读交接校验](../docs/architecture/caption-trial.md#只读交接校验)（含跨库登记/独立回执串用反例），不改变原导出能力。

FP04 的[保存与撤销时序](caption-history.json)和 [62 个反例](caption-history-reject.json)复用原 E01 与模拟词时。下方命令会一并检查 r3、r4 快照、原键重放、冲突和固定版本显示。[联调说明](../docs/architecture/caption-history.md)区分本地字幕、历史回查与仍只支持 r1/r2 的导出。

FP04 的[模拟词时与字幕纠错](captions.json)和 [50 个反例](captions-reject.json)单独读取 E01 两版工程。下方两条命令会核对切点、片段实例、版本和显示纠错。[复跑说明](../docs/architecture/captions.md)另附可选的媒体报告和实际解码校验。

FP07/12 的[断线时序](recovery.json)和 [38 个反例](recovery-reject.json)复用 E01 编辑与回执。下方两条命令也会运行这组用例。[核对记录](../docs/architecture/recovery.md) 区分内存回放、服务端事务实测和待验收的浏览器行为。

第三轮新增 [E01 正例](e01.json)、[60 个反例](e01-reject.json) 和[多源映射及实测说明](../docs/architecture/e01.md)。同一对命令依次运行原 M1 和 E01。E01 的 bindings/imports 是 AI 入口请求，decision/project/resolvedClips 是输出，其他字段仅供对应模块分段读取。不要把整份文件提交给任一接口。

main 已选 A1 作为隔离原型基线。architecture 维护本目录，改动先与消费方核对。这里固定可以共同复跑的行为，未冻结整套 API 或生产栈。仅使用合成输入，不外发、不调用付费服务。

在仓库根目录分别运行以下命令。Python 3.10+ 和 Node 22 均只需标准库。

```sh
python contracts/check.py
node contracts/check.mjs
```

两端直接读 [m1.json](m1.json)。[reject.json](reject.json) 每行为一个三元组，依次为点分路径、替换值、预期拒绝原因。每次从正例深拷贝，数字路径表示数组下标，末项允许添加字段。错因不符或漏拒绝均退出失败。原因是测试标签，不规定 HTTP 错误码。校验只覆盖此窄样例，不能作为通用请求校验器。Python 还核对 [07](../docs/07-backend.md) 的工程和请求原文。无需 checkout 其他分支。

## 时间投影 time

- 编辑时间为 0 至 2^53−1 的整数微秒，非空区间 [inUs,outUs)。有理数在本样例以 [分子,分母] 表示，分母为正，PTS 用十进制字符串。中间运算用 Fraction 或 BigInt。字段是测试输入，未规定 probe 的线上封装。
- 应用 edit list 与音频有效起点修正后，选中流 firstPts × timeBase 的最小值为共同 origin，单位秒。此例音频 −4800/48000，视频 0，视频比音频晚 100000 微秒。各流不得独自归零。没有音轨时只取有效视频流。
- [源起点,源终点) 两端转换为 ceil((origin + us/1000000) / 输入时间基)。仅选实际存在且起始 PTS 落在该区间的帧。示例索引为稀疏合成序列。视频时间基 1001/30000，第一段对应 [30,31)，仅选 30。相邻 next 对应 [31,33)，31 缺失，仅选 32，33 归右。输入时间轴被改写时先换算原点，不能套用本例 tick。
- 输出按每个绝对工程边界计算 ceil(us × rate / 1000000)，相邻结果相减。示例在 30000/1001 fps 下为 31、2、27 帧，在 48 kHz 下为 48816、4033、43151 个采样。逐段向上取整会分别多一帧和一个采样。源帧筛选与输出计数独立测试，不将两组区间当成同一次渲染。

## 编辑投影 edit

project 和 request 对应 07，before/after 依次为工程时长和 note 起点。删除 a 的源区间 [2000000,3000000) 后 b 起点为 4000000，时长 9000000 → 8000000，note 从 6000000 移到 5000000。receipt 是 POST P/edits 的 200 正文，分别保留旧、新坐标失效范围。pending 表示 r2 已保存，精看还未完成。同键同体重放原成功，新键仍基于 r1 则 409，正文见 conflict。未在这里模拟事务。

## 导入投影 import

以 [backend 256e282 示例一、二](https://github.com/yujintao0927/frame-pick/blob/256e282/docs/backend/api.md) 为准。P = /api/v1/projects/{projectId}。样例中的 status/body 仅分隔 HTTP 状态和正文，GET 快照直接给正文。三条线路相互独立。

| 场景 | M1 约定 |
|---|---|
| u1 坏文件 | 相比 07 的同步 assetId，POST P/uploads/{id}/complete 仅在块齐后返回 202、uploadId、state=uploaded、jobId。同键重放原 202。经合并、整件校验和探测后，GET P/jobs/{id} 的 invalid 为 failed + probe + probe_failed。INVALID_MEDIA 不重试，重新选文件建会话 |
| u9 探测通过 | ready 表示 succeeded + probe + ready，顶层 assetId 可引用，完整处理另查 verification。任务 state 和文件 uploadState 分离。上传会话自身用 state，按 open → uploaded → probing → ready 或 probe_failed 变化，摘要错误另为 integrity_failed。已有同权且可复用内容仅在创建会话时可直接 200 ready。代理另行生成 |
| u3 临时故障 | unavailable 是有界退避耗尽后的 PROBE_UNAVAILABLE。POST P/jobs/{id}/retry 返回 202 和新 jobId，复用已校验原件。latest 为 GET 上传会话的最小投影。先匹配最新 jobId，再在该任务内比较递增 seq。events 只投影这两字段，accepted 是接收的零基下标。j3 的 8 不能覆盖 j4 的 2，j4 的迟到 1 也丢弃。recovered 是新任务成功快照 |

## 素材完整解码验证 verification

与 [backend 91d9808](https://github.com/yujintao0927/frame-pick/blob/91d9808/experiments/backend-import/README.md) 对齐。GET P/assets/{assetId}/verification 返回独立快照。顶层 verification 与 import 并列，不扩充或改写旧任务。探测可读首帧的截半 faststart MP4 仍可能在中途解码失败。ready 仅允许引用素材 ID。即使直接复用素材也应核验当前状态。

| 快照 | 完整处理 | 行为 |
|---|---|---|
| 无回执、查询失败、字段缺失或矛盾 | 禁止 | 不推断成功，重新查询权威快照 |
| pending / running | 禁止 | usable=false，无 error，等待验证 |
| succeeded | 有条件允许 | 必须匹配当前工程内的当前 assetId，stage=verify、usable 为布尔 true 且没有 error 字段，同时满足访问权限和用途授权 |
| failed | 禁止 | usable=false，保留历史导入回执。DECODE_FAILED 带 message、requestId 和 retryable=false。隔离该素材，停止依赖它的处理，提示替换原件，不影响其他素材和此前有效成片 |

替换原件使用新 assetId，先清空当前验证结果。非当前素材回执直接忽略，既不能放行，也不能撤销当前素材的有效验证。同一素材并发查询用本地请求序号丢弃过期响应，不能拿导入 seq 比较验证结果。服务端在开始完整处理及登记结果前复核当前素材、验证状态和授权。验证通过不替代导出规格、帧序列和音频采样验收。

在 m1.json 的 verification.scenarios 中，current 指向 import 下的快照名，events 是按到达顺序引用的验证快照名，allowed 第一项为尚未收到回执时的结果，后续每项对应一次到达。A 成功和 A 失败是两个独立试验。C 为替换场景使用的另一素材。VERIFY 表示回执不合约，GATE 表示处理许可推演有误。DECODE_FAILED 为此次固定的失败切片，临时执行器故障另议。

**交叉验证**　在临时目录复跑 backend 91d9808 的 8 个测试，额外对完整及截半 MP4 的 pending 和终态应用该组测试的字段比对方法（动态 ID 按类型并核引用），共 10 项通过。running 只做合成验证。frontend 0c7d14d 原有 7 个导入测试通过，仅证明旧投影兼容。两端新增验证行为由本目录脚本检查，未验证真实浏览器和下游执行拦截。

## 未定项与证据边界

首帧前空档显示、VFR 空洞和尾帧保持、无可用视频帧时交互、HDR 转换、编码填充裁决与代理误差阈值另议。媒体组建议无音轨标 NO_AUDIO、跳过转录、显式记录补静音范围，待媒体联调确认。探测可读不能证明整片可解码，最终 verify 还需检查完整解码、逐帧 PTS 和去填充后的采样数。

[首轮实验](../docs/architecture/review.md) 与[原脚本](../docs/architecture/check.py) 保留，单独依赖 FFmpeg。本目录不验证浏览器播放、真实上传、数据库幂等、模型质量或服务器容量。
