# 合成媒体回归实验

仅测试 [媒体算例](../../docs/05-media.md)，不读取用户素材。运行一次会新建系统临时目录并打印绝对路径。需要 Python 3.10、FFmpeg 和 ffprobe 同版（实测 9.1，含 lavfi、libx264、原生 AAC、PNG、MOV、framemd5），以及一个可读的简体中文字体。无需 GPU 或服务端密钥。

## 在仓库根目录执行

先将 FFmpeg 的 bin 目录加入当前 shell 的 PATH。可从 [FFmpeg 下载页](https://ffmpeg.org/download.html) 选择构建。Windows 实测使用 [Gyan essentials](https://www.gyan.dev/ffmpeg/builds/) 9.1，ZIP SHA-256 为 `b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd`。滚动下载地址可能已更新，须核对对应版本。

PowerShell 示例，依赖装入新建的临时虚拟环境。

```powershell
$envRoot = Join-Path $env:TEMP ("fp-" + [guid]::NewGuid())
uv venv --python 3.10 $envRoot
$py = Join-Path $envRoot "Scripts/python.exe"
uv pip install --python $py numpy==2.2.6 pillow==12.3.0 psutil==7.2.2
$env:FP_FONT = Join-Path $envRoot "NotoSansCJKsc-Regular.otf"
curl.exe -fLsS https://raw.githubusercontent.com/notofonts/noto-cjk/main/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf -o $env:FP_FONT
Get-FileHash $env:FP_FONT
ffmpeg -version
ffprobe -version
& $py -B experiments/media-engine/run.py
```

字体 SHA-256 为 `2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b`。Linux 可在虚拟环境安装同版本包，设置 FP_FONT 为字体绝对路径后运行同一脚本。依赖就绪后可离线运行。不要启用 Python 优化模式。

## 如何判断结果

- 退出码 0 表示所有断言通过。失败时查看异常和 FFmpeg stderr，临时目录保留已生成的文件及阶段指标。每次运行独立，查看完可删除本次目录。
- 对照 r1.mp4、preview.mp4、final.mp4。上边九个黑白块从左到右为低位到高位，最高位区分 B，低八位是源帧编号。check.png 对应删除后 5.5 秒，期望 B / 075、中文提示和移动勾号。wave.png、speech.wav 分别为波形图和 16 kHz 单声道测试音。
- metrics.json 保留流信息、版本、耗时、内存、字节数、寻址和误差。decimal 是反例观测值，其他版本可能得到不同数字。ticks 和文件回读都必须与参考 PTS 逐项相等。不要将目录、日志或媒体加入 Git。
- [报告与接口建议](../../docs/media-engine/README.md) 记录适用范围和未覆盖项。
- 单独运行 `& $py -B experiments/media-engine/test_offsets.py -v` 可复测[非零原点、VFR 帧间裁剪与拼接错位](../../docs/media-engine/offsets.md)。该实验使用相同依赖，在新临时目录中生成代理预览、原件导出和两个故障对照。
- 复用 [E01 第三轮](e01/README.md) 的回放目录，运行 `& $py -B experiments/media-engine/test_captions.py "$work/evidence"`，可复测[模拟字幕投影、纠错、像素和音轨](../../docs/media-engine/captions.md)。
- 同一回放目录运行 `& $py -B experiments/media-engine/test_framing.py "$work/evidence"`，可复测 [r2 横竖版预览与导出](../../docs/media-engine/framing.md)。检查四路样片和裁切、遮挡、代理丢失细节三个反例，临时目录保留每份样片的 18 张解码截图与 report.json。
- [T08 写入失败与中断保护](../../docs/media-engine/export-guard.md)使用 `test_export_guard.py`，传 E01 的 `$work` 根目录和可信的后端调用方目录。另需后端 Python 依赖，离线运行，不接数据库。检查五种故障、旧片摘要、尝试目录清理及重试成片的逐帧来源和音轨。
- [单版 JSON 离线字幕试渲染](../../docs/media-engine/caption-trial.md)使用 `test_caption_trial.py`，传 E01 的 `$work/evidence`，可选再传后端交接目录。检查合成对照与模拟后端交接的 r4/r3/r2 倒序生成、纠字、撤销、帧区间、音轨和 62 字逐字覆盖，并核对四份固定 worker 指纹未变。独立命令为 `caption_trial.py <handoff> [out]`。
