# FP02/03 局部复核与源片定位

本机只读实验。前端、媒体与架构约定将文本复核和媒体定位分开。下列字段只用于对照现有样例，不新增接口、持久化命令或播放授权。

## 文本复核

AI `4ddcd72` 的 `editor_probe.py` 用模拟工程和绑定演示选择。按 `inputId` 回到本仓库 `eval/inputs.jsonl`，核对不含换行的输入行 SHA-256，再按 `segmentId` 找整句。对 UTF-8 紧凑 JSON 数组 `[segmentId, 原话]` 重算 `segmentDigest`。四字段引用和整句均须一致。应用本地选择前还要核对工程、基线版本、全部相关绑定的转录版本、资产和实例，暂缓也不能沿用过期引用。

| 样例 | 可展示的结果 | 播放边界 |
|---|---|---|
| E03 选择或暂缓 | “十份”和“十五份”保留原话。示例选 a 仅展示变化，暂缓保持原状 | 没有实例，不能据此判断事实或播放 |
| E02 局部换序 | a、b、d 变为 d、b、a，b 与 d 仍待确认 | 有模拟实例，无媒体授权 |

两例不读取 E01 媒体。相同字母、文字或模拟实例 ID 都不能跨样例定位。

## E01 的独立入口

先用 `check_e01` 和 `check_captions` 校验基准。测试中的选择只保留工程、版本、逻辑来源、授权资产、剪辑实例、转录引用与可选词 ID。时间取自当前模拟转录，实例取自指定快照。用 `imports` 对照来源和实际资产，按资产核对 `saved/current` 的读取权、权限版本、验证代次和成功可用状态。入选和渲染许可不能替代读取权。这里只计算坐标，实际交付前仍须由媒体侧复核当前版本和所覆盖来源的授权。

| 选择 | 半开区间结果 |
|---|---|
| a / db-13 / mock-a 的 cv，源 [1, 1.4) 秒 | r1 为 [1, 1.4)，重新选择 r2 为 [0, 0.4) |
| r2 的 sent 或 mock-a-cross 的 sent | 源 [0.6, 1) 已删或 [0.6, 1.12) 跨切点，均返回 `source-only`。不提供工程坐标、原片或链接，原片需另核授权 |
| 无词级选择，或已绑定词完全没有起止时间 | 回听整个保留实例。r2 的 a 为 [0, 1)，j 为 [1, 3)，不推断词界 |
| 旧工程版本、转录变更、未知词、残缺时间、失权、错误或重复实例 ID | 拒绝。即使只查已删词也先核权，同源复用须各有实例和转录绑定 |

1 倍速下，对完全保留的源区间两端加 `startUs - inUs`。不裁短跨切点的原话。重复实例、缺词时和失权为内存反例或对照，不改写工程。合成音为正弦音，逐帧条码和采样计数无法证明真人词界、听感或浏览器播放。

## 复跑

在 architecture 根目录使用已配置媒体依赖和 FFmpeg 的 Python。下例的 `$py` 为该解释器，`$root` 为已有 E01 合成回放根目录，含 `sources/manifest.json`、MOV、`evidence/bindings.json` 和 r1、r2 证据。MOV 采用实测绑定摘要，不能使用契约占位摘要。

```powershell
$work = Join-Path $env:TEMP ("fp-context-" + [guid]::NewGuid())
New-Item -ItemType Directory $work | Out-Null
git archive --format=tar -o "$work/ai.tar" 4ddcd72 experiments/ai-director eval
git archive --format=tar -o "$work/media.tar" d0fa31d experiments/media-engine
tar -xf "$work/ai.tar" -C $work
tar -xf "$work/media.tar" -C $work
$env:PYTHONPATH = (Resolve-Path contracts).Path
$ai = "$work/experiments/ai-director"
& $py -B contracts/source_context_test.py -v
& $py -B contracts/verify_editor_probe.py "$ai/editor_probe.py"
& $py -B -m unittest discover -s $ai -p test_editor_probe.py
& $py -B "$work/experiments/media-engine/test_source_context.py" $root
```

本机复跑包含 8 项架构测试、3 个文本预览、6 次整句核对、12 次摘要篡改拒绝、3 项 AI 测试和媒体的 9 个拒绝场景。媒体脚本另建临时目录写五份合成 WAV。a 的保留段为 48000 采样，a/j 接缝前后各 200 毫秒共 19200 采样。原回放目录只读。

## 逐源授权与交付前复核

本轮固定媒体 `ea3fd6b`、后端 `530a757`。只核对已有实验，未引入播放接口。按显式选择的工程和版本查固定引用，不能用最新 head 替代所选版本。

| 场景 | 判定 |
|---|---|
| 工程回听 r2 [0.8, 1.2) 秒 | a 源 [1.8, 2) 加 j 源 [0, 0.2)，每侧 9600 个采样。任一覆盖源失权，整段拒绝。恰止于 1 秒只检查 a，恰从 1 秒起只检查 j |
| 读取已有素材 | 逐源核对实例、资产、读取权、验证可用性、权限版本与验证代次。单独关闭渲染权且代次不变仍可定位。整片导出另要求所有入选源可读且可渲染 |
| 原片 | 工程选择不能授予原片访问。未入选 f 即使两权为真也没有版本绑定。后端缺独立原片用途、授权窗口和期限，`source-only` 不返回字节。媒体单源窗口只是本地试验条件 |

**媒体内存对照。** `6e96b01` 接受数值 1 冒充可用、浮点代次和回调内撤权后的结果。`ea3fd6b` 复跑单源读前 15 次拒绝、读后撤权丢弃，跨缝 49 次拒绝均零交付，含缓存命中后失权。其时序由同步回调驱动。另测该版本单独调用 `validate_position` 时，仅换工程 ID 仍通过，按新授权重新构造位置也能通过。入口仍须独立校验工程和版本保存的引用，不能仅刷新缓存中的代次。

**临时 PostgreSQL 对照。** 后端 `test_post_decode_recheck` 在新事务内注入失权并回滚。[独立用例](../../contracts/verify_playback_snapshot.py)复用后端一次性库夹具，以真实导入的 MOV 解码两段 PCM。先验证有效交付，再重新解码，另一连接提交 j 撤权。保留的 REPEATABLE READ 事务仍能查到两段。交付前新开的只读事务只允许单独 a，整段因 j 返回 `ACCESS`。恢复 j 读取权并递增权限版本，同时递增 a 验证代次后，旧事务仍通过，新事务两侧均为 `SOURCE_CHANGED`。拒绝时交付回调调用数为零。这里使用真实事务和解码，交付用 Mock 计数，未证明在线服务原子性，最后一次检查与实际发送之间仍有时间差。

在上文环境中另备后端 Python 环境 `$bp`、本机已缓存的 `postgres:16-alpine` 和 Docker。下列命令只写新建临时目录与夹具自建即销毁的临时库。`$root/sources` 需为完整十源合成目录。

```powershell
$joint = Join-Path $env:TEMP ("fp-auth-" + [guid]::NewGuid())
foreach ($pair in @("backend 530a757", "ai-director adb619e", "media-engine ea3fd6b")) {
  $name, $rev = $pair.Split(" ")
  New-Item -ItemType Directory "$joint/$name" -Force | Out-Null
  git archive --format=tar -o "$joint/$name.tar" $rev experiments eval
  tar -xf "$joint/$name.tar" -C "$joint/$name"
}
$env:FP_TRIAL_CONTRACTS = (Resolve-Path contracts).Path
$env:FP_E01_SOURCES = Join-Path $root sources
$env:PYTHONPATH = $env:FP_TRIAL_CONTRACTS
$media = "$joint/media-engine/experiments/media-engine"
& $py -B "$media/test_playback_access.py" $root
& $py -B "$media/test_playback_seam.py" $root
$back = "$joint/backend/experiments/backend-import"
$env:PYTHONPATH = "$back;$env:FP_TRIAL_CONTRACTS"
& $bp -B -m pytest -p no:cacheprovider -q "$back/test_source_context.py" contracts/verify_playback_snapshot.py
```
