# E01 从 B1 决策到成片

使用 [媒体实验环境](../README.md) 和 ai-director 工作区。仅使用仓库的合成文字。B1 由 3d5fba8 的 director.py 生成，clips.py 和 e01-sources.json 由 ai-director 提供。运行前确保该目录包含这三个文件。PowerShell 在 media-engine 仓库根目录执行。

```powershell
$ai = '../ai-director/experiments/ai-director'
$out = Join-Path $env:TEMP ("fp-b1-" + [guid]::NewGuid())
& $py -B "$ai/director.py" $out --inputs eval/inputs.jsonl
& $py -B "$ai/clips.py" "$out/B1.jsonl" "$out/project.json"
& $py -B experiments/media-engine/e01/test_e01.py "$ai/e01-sources.json" "$out/B1.jsonl" "$out/project.json"
```

## 验收与实测

- 先校验输入行摘要、方法、无待确认项、分组完整性、工程顺序和时长。仅支持本例 1 倍速整段。按上传序 h c a g d i b f j e 绘制十段中文测试图，帧顶端十位条码的高四位代表字母序号，低六位代表帧号。每段 [0,2000000) 微秒、25 fps、320×180，配不同正弦音。
- 拼接清单直接取 project.clips。独立验收按 B1.order 比对解码帧，另按 E01 允许的两种顺序检查内容约束。目录内保留 e01.mp4 和逐帧 receipt.json。媒体端不参与选片。
- 直接使用交接工程实测 a j g d h i，每段 0–49，300/300 帧相同，成片 12 秒、576000 个采样。试音 e、未完成 b、反义 c、另一遍 f 各零帧。g 一次，d 在 [6,8) 显示个人贡献补充。
- 独立复跑与交接文件 SHA-256 相同。B1.jsonl 为 `66f4e026f49c228eea6e33ce8469b0bc4789a18ecf20fd0965d0e86dbb646b8f`，project.json 为 `27acc76e7aa5b92d512e789b580d910a62872c40a6cdd78ca229576f57838374`。换行差异可影响文件哈希。
- 仅验证合成文字决策与帧执行的连接，未测试 ASR、真人表达、音素对齐或自然度。
