# M1 跨端契约样例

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
| u9 合法文件 | ready 表示 succeeded + probe + ready，顶层 assetId 可用。任务 state 和文件 uploadState 分离。上传会话自身用 state，按 open → uploaded → probing → ready 或 probe_failed 变化，摘要错误另为 integrity_failed。已有同权且可复用内容仅在创建会话时可直接 200 ready。代理另行生成 |
| u3 临时故障 | unavailable 是有界退避耗尽后的 PROBE_UNAVAILABLE。POST P/jobs/{id}/retry 返回 202 和新 jobId，复用已校验原件。latest 为 GET 上传会话的最小投影。先匹配最新 jobId，再在该任务内比较递增 seq。events 只投影这两字段，accepted 是接收的零基下标。j3 的 8 不能覆盖 j4 的 2，j4 的迟到 1 也丢弃。recovered 是新任务成功快照 |

## 未定项与证据边界

首帧前空档显示、VFR 空洞和尾帧保持、无可用视频帧时交互、HDR 转换、编码填充裁决与代理误差阈值另议。媒体组建议无音轨标 NO_AUDIO、跳过转录、显式记录补静音范围，待媒体联调确认。探测可读不能证明整片可解码，最终 verify 还需检查完整解码、逐帧 PTS 和去填充后的采样数。

[首轮实验](../docs/architecture/review.md) 与[原脚本](../docs/architecture/check.py) 保留，单独依赖 FFmpeg。本目录不验证浏览器播放、真实上传、数据库幂等、模型质量或服务器容量。
