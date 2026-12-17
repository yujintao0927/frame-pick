# W04 离线实验

从仓库根目录运行。B0、B1 和评分投影仅需 Python 3.10+ 标准库。输出目录必须不存在，避免旧结果混入。仅输入公开合成数据。详细结果见 [实验报告](../../docs/ai-director/README.md)。

```powershell
$exp = 'experiments/ai-director'
$run = "$exp/runs/demo"
python -m unittest discover -s $exp -v
python "$exp/director.py" "$run/core"
# 评分依赖 evaluation 0bc3261。合入后将下行改为 $ev = 'eval'
$ev = '../evaluation/eval'
python "$ev/score.py" "$run/core/B0.jsonl"
python "$ev/score.py" "$run/core/B1.jsonl" --out "$run/b1-report.json"
python "$exp/director.py" "$run/edge" --inputs "$ev/edge/inputs.jsonl"
python "$ev/score.py" "$run/edge/B1.jsonl" --edge
```

修订版 director.py 的 SHA-256 为 `36ced8e9b29bb9cfabd0fc67bf7208f31ca36f2935b91341e83a4c7999bb31e1`（LF）。用 `Get-FileHash "$exp/director.py"` 核对。主集和边界集共 15 条 id/order/drop/review 与 evaluation 0bc3261 的 B1-retest 和 B1-retest-edge 快照逐项一致，metadata 不参与比较。

回放初版可在独立检出 4b6c766 后使用相同的 director.py 命令，或直接用 evaluation 的 snapshots/B1-core.jsonl 与 B1-edge.jsonl 作为评分器 --against 输入。

## 本地 C1

仅此步骤需要额外下载。以下按本轮 Windows x64、Python 3.10 和 uv 环境复现，约 1.12 GB 权重，不请求外部推理服务。先执行上面的基线命令建立 demo 目录。一个新实验换一个 run 路径。模型推理入口固定读取仓库 eval/inputs.jsonl，模型只见逐条 brief、segments 和可选 context，不接收样例 id、评测文件、其他样例或规则输出。安装和下载结束后可断网运行。

```powershell
uv venv --python 3.10 "$run/env"
$py = "$run/env/Scripts/python.exe"
uv pip install --python $py --only-binary :all: llama-cpp-python==0.3.19 --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
$model = "$run/model.gguf"
curl.exe -fLsS -o $model https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf
if ((Get-FileHash $model).Hash -ne '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e') { throw '模型摘要不匹配' }
& $py "$exp/local.py" $model "$run/raw.jsonl"
& $py "$exp/local.py" $model "$run/rank.jsonl" --ranked
foreach ($name in 'raw','rank') {
    python "$exp/director.py" "$run/$name" --raw "$run/$name.jsonl"
    python "$ev/score.py" "$run/$name/C1.jsonl" --out "$run/$name/report.json"
}
```

prompt.txt + schema.json 是数组版。--ranked 在原提示后追加 ranked.txt，按每条输入键生成整数枚举 Schema。local.py 原样记录 response、finish、用量、耗时和输入行摘要，不读评分器。director.py 单独解析，拒绝重复键、陈旧摘要、截断、并列正名次、未知或重复 ID、遗漏与空组。无效样例写 rejected.json，候选缺行由评分器计失败，全拒时 C1.jsonl 为空。拒绝不会自动改用 B1。模型加载或推理进程异常会非零退出，保留已写行，勿将半成品当完整运行。缺失响应仍可离线复核。

runs/ 只留本机，含运行记录，禁止提交。跨机器可能因推理库、硬件和数值精度而变化。生成与评分必须分进程，留出集由评测方另行隔离。
