# 技术选型与边界

2026-12-17 · 提议 ADR-A01–04，关联 D02、D04、D06–09。资料为官方规范、项目文档与 MDN，均在本轮查阅。推荐顺序依据单机维护负担、正确性、降级能力和验证成本。实际性能见[验证清单](review.md)。

## A01 · 浏览器编辑器

优先 TypeScript + React + Vite 的客户端应用，首测桌面 Chromium。Vue 也能实现相同播放层，团队已有更成熟的 Vue 原型时可保留；两者都要把高频播放与组件刷新解耦。私人编辑器没有首屏搜索收录需求，暂不维护 SSR 服务。浏览器只持有一小段解码窗口。

| 技术 | 首轮用途 | 限制与替代 |
|---|---|---|
| DOM + React | 可访问的按钮、中文输入、文稿、选区和虚拟化轨道。用[外部状态订阅](https://react.dev/reference/react/useSyncExternalStore)读取编辑会话 | 拖动只更新局部临时状态，松开提交。播放头按媒体时钟绘制，避免每帧重建整个视图 |
| video + Canvas 2D | 按鉴权 Range 读低分辨率代理，预取相邻片段。Canvas 画波形、缩略图和图层，独立 DOM 提供键盘焦点 | [帧回调](https://developer.mozilla.org/en-US/docs/Web/API/HTMLVideoElement/requestVideoFrameCallback)可能晚一个刷新周期。按 mediaTime 映射时间，跨片无缝播放要求高时切到服务端拼接预览。回调不能证明逐帧准确 |
| [WebCodecs](https://www.w3.org/TR/webcodecs/) | 第二阶段在 Worker 中试短窗口精细拖动、缩略帧，按具体 codec 配置探测 | 仍需容器解封装、关键帧索引、解码队列背压与 VideoFrame.close()，见 [MDN](https://developer.mozilla.org/en-US/docs/Web/API/WebCodecs_API)。缺能力时请求服务端帧，不要求用户转码 |
| [WebGL](https://developer.mozilla.org/en-US/docs/Web/API/WebGL_API) | 多图层缩放、透明合成和特效在 Canvas 实测掉帧后试 | 纹理上传、上下文丢失、色彩与显存限制增加维护成本。保留 Canvas 或服务端合成降级 |
| [Remotion](https://www.remotion.dev/docs/renderer/render-media) | M3 可对比版本化 React 图解模板，预渲染透明素材后进入现有计划 | 引入 Node、浏览器渲染和额外字体、资源等待与并发控制。按实际主体和自动化场景复核[许可](https://www.remotion.dev/license)，不假设永久免费。禁止执行模型生成的组件代码 |

**快预览与精看**。代理预览以一条媒体时钟为准，音频复杂时读服务端预混音轨或合成片。跳转递增序号、取消旧请求，切项目释放缓存。时间轴坐标从视口起点和每秒像素换算，落点交服务端校验。字体未齐、映射有误差或不支持的图层显式标为近似。精看从原件按同一计划生成指定帧或短片，带上混音与转场所需前后文，截回目标区间。最终验收以导出解码为准。

## A02 · 后端与任务

| 候选 | 优势 | 代价与取舍 |
|---|---|---|
| Python + FastAPI + Pydantic | HTTP 校验、类型导出和分析生态共用，进程间传引用即可 | CPU 密集逻辑不放事件循环。[BackgroundTasks](https://fastapi.tiangolo.com/tutorial/background-tasks/) 适合短小附带工作，不能提供本项目要求的持久租约和恢复 |
| TypeScript + Node 或 Java + Spring Boot | 前者方便与 UI 共享类型，后者适合已有 Java 服务和事务设施 | 两者仍要隔离 FFmpeg，并维护 Python 分析边界。若已有团队设施或压测显示 API 瓶颈，再比较同接口实现 |
| PostgreSQL 任务表 | 版本、作业、幂等和预算可同事务提交。[SKIP LOCKED](https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE) 适合队列领取 | 多一个数据库进程和备份对象。跳锁视图不完整，不能用于读取工程一致状态。监控长事务、索引、积压和清理 |
| SQLite 或已有 MySQL | SQLite 便于离线探针，[WAL](https://sqlite.org/wal.html) 仍限单写。已有可运维 MySQL 时可省实例 | SQLite 顺序实验无法证明多进程领取。复用 MySQL 前用目标版本与隔离级别验证抢占、锁等待、幂等和恢复，避免双数据库适配 |
| Celery + broker | 适合已有多节点任务路由、独立资源池 | 仍需业务幂等、费用与结果事务。单机先省 Redis/RabbitMQ、双写与额外恢复链路 |

## A03 · Python 与媒体执行

[ffprobe](https://ffmpeg.org/ffprobe.html) 获取流、帧、包信息，按需建立呈现索引。[FFmpeg](https://ffmpeg.org/ffmpeg-filters.html#trim) 做解码、代理、trim/atrim、时间戳变换、缩放、叠加、混音与编码。trim 不自动重置时间戳。拼接前统一规格并按共同原点处理偏移。按秒截断与显式 PTS 的实测差异见[探针](review.md)。

Python 只编排参数、索引、分析和质量检查。启动受限子进程，传参数数组和由白名单构建的滤镜图，用户文本经安全的图层资源传入。读进度管道、限制 stderr、超时终止整组。长片用文件引用和流式处理，避免逐帧穿过 HTTP 或在 Python 堆中保留整片。仅对确需逐帧分析的窗口试 PyAV，记录底层库差异。语音识别和视觉模型使用独立依赖环境或子进程，先比较本地可用模型与获准 API，再决定是否常驻 GPU。

编译器只计算一次字体回退、换行、基线、安全区、裁切和图层顺序。优先服务端把中文排版栅格化为透明图层，浏览器缩放同一图层，固定字体摘要、颜色矩阵、范围和 alpha 约定。首轮先测 SDR，未知 HDR 或缺字体提示不支持或要求精看，禁止悄悄套用不同转换。用同源帧 ID、字幕框、音频样本边界和解码画面分别验收，代理压缩不要求字节相同。

## A04 · AI 接入与记忆

统一适配器输入为任务、证据引用、可用动作、上下文、预算凭据引用、截止时间和 schema 版本。输出为候选或拒绝、错误类型、provider、model、请求号、用量和延迟。能力表区分文本、图像、结构化子集、最大输入、计费单位和对账能力。按任务选择，不把供应商会话作为数据库。

- **B0/B1** 保留导入顺序版和规则版，先做静音、文本重复与明确拍摄顺序。冲突或无法核实的重录保留备选。先对同一转录跑基线，再用 C1 比较增益。
- **Codex CLI** 仅提议作为获准的离线对照。[非交互模式](https://developers.openai.com/codex/noninteractive/) 可用 `codex exec --ephemeral --sandbox read-only --output-schema plan.schema.json -o plan.json -`，受控进程从 stdin 输入最小证据，收集最终 JSON。另启 `--json` 时区分事件流与最终对象。独立临时 HOME、无项目脚本或 MCP、禁工具和任意网络，只准所需模型出口，外层容器限资源。无法保证隔离则不用。先核[登录方式](https://developers.openai.com/codex/auth/)、后台使用资格与费用，不能复用开发者个人会话。
- **服务端 API** 优先验证可控的直接请求。[OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) 与 [Gemini 结构化输出](https://ai.google.dev/gemini-api/docs/structured-output) 分别转换支持的 schema 子集。先适配一种，再用相同样本换第二种。拒绝、截断、格式失败、引用不存在和权限失败分别处理。即使 JSON 合法仍校验来源、冲突、预算与锁。无授权不外发，也不自动向第二家重试。
- **成本** 先复用转录与索引，按句取证、只在歧义处选关键帧。缓存包含身份、授权、证据、意图、锁、记忆代次、模型、参数和提示版本。记录输入输出、音频分钟、图片、失败与重试，按当期价表结算，区分本地资源与外部账单。有效成片分钟为零时报 N/A，单列失败开销。
- **个性化** 按 owner、题材、平台与生效时间查结构化反馈。区分纠错和偏好，保留证据、反例、版本和撤回标记。授权与锁优先，本期指令高于历史。暂停学习和停用既有偏好分开。删除递增代次，清理索引、缓存和待执行上下文，禁止从旧事件重建。冷启动保持中性。
- **评测** [输入与标签](../../eval/README.md) 物理分开提供给生成和评分步骤。按期划分、按时间回放，留出组禁止进检索和提示。固定 runId、输入摘要、授权代次、模型与提示、候选、工程版本、渲染依赖及成本。先比选段，再固定选段比包装，另做记忆开关对照。执行 [09](../09-evaluation.md) 的分母和失败切片规则。
