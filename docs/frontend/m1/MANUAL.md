# 局部复核 · 整句文本实验

在仓库根目录运行 `npm --prefix docs/frontend/m1 run dev -- --port 19461`，打开 [本地复核页](http://127.0.0.1:19461/manual.html)。无需 E01 运行目录、令牌或数据库。原型沿用现有样式，仅验证交互。

## 复核路径

1. E03 的 a、b 分别说「我一共投了十份。」「我一共投了十五份。」点击「查看原话」将焦点移至整句。原顺序为空，未预选正确答案。可保留两句、选一遍或暂缓。暂缓没有保留引用，仍待核对。
2. 选择 a，撤回后选 b。切换看片、文稿、多轨和深浅主题，草稿仅保留第二句。看片并列两句，文稿显示原文上下文，多轨按来源分行，不绘制时间轴。E02 文稿中的 c 仅作原文上下文。
3. 切到 E02。a、b、d 是原顺序。交换 a/d 后预览 d、b、a，b/d 仍待核。再交换 b/d 或确认 b/d 维持先后均冲突，保留原草稿。重开后先维持 a/d，再换 b/d 得到 a、d、b。撤回 a/d 仍保留 b/d 的换序。
4. 展开「模拟工程变化」。分别在有草稿时模拟版本变化和同文重转录，旧选择和暂缓都失效。切换、重开样例或刷新会清空选择。默认即时预览，无服务回执或提交入口。

## 同版撤回与迟到预览

展开「本地延迟测试」，启用手动送达。页面展示选项时就签发一次性操作标识。「留存按钮」保留当时的标识，触发时不会重新签发。每次有效操作从在途选择全集或上次完成的草稿重算，送达按钮仅持有结果标识。撤回发起时旧按钮立即失效。新选择冲突时保留上次完成的草稿，更早的在途结果也失效。重开后保留测试记录用于重放，旧标识不能进入新会话。可在没有在途结果时清空记录。

从空记录依次复跑，结果编号对应 manual-check.js 的实际点击顺序。

| 场景 | 送达顺序 | 观察 |
| --- | --- | --- |
| 首次选 a 尚未送达，留存按钮再撤回 | 2、1 | 撤回在途时触发留存按钮即拒绝，1 迟到仍待核 |
| 选 a，留存按钮，都保留，撤回，再选 b | 3、5、6、4、6 | 旧按钮、4 和重复的 6 均被拒绝，保留 b |
| 新选 a 后重开 | 7 | 仍待核 |
| E02 保留 a/d，再换 b/d | 9、8 | 两组均保留，顺序 a、d、b，换 a/d 冲突 |
| 撤回 a/d，再维持 b/d | 11、10 | 仅 b/d 已选，顺序 a、b、d |
| 保留 a/d 在途，再尝试换 a/d | 12 | 新操作冲突，12 不可恢复，b/d 保留 |
| 分别在途变更版本、同文重转录 | 13、14 | 两次均拒绝，原话不变 |

## 对照和边界

- `manual.bceb966.json` 取自 AI 组 bceb966 的 `manual.py --inputs eval/inputs.jsonl --case E03 --demo` 和 E02 的同一命令，去掉 examples。测试按原始 JSONL 行和片段对计算 SHA-256。页面按 inputId、inputDigest、segmentId、segmentDigest 回查整句，校验组与原话。十个备选回答逐字段对照 Python 输出，simulated 固定为 true，afterRef 为空。confirmed 只表示模拟选择。
- `heads.4ddcd72.json` 来自 AI 组 4ddcd72 的 `editor_probe.py` 中 HEADS。工程、版本、资产、实例、转录标识均为模拟值。回答外另存当轮工程快照与打开轮次。每次显示草稿都与当前内存快照核对。E03 缺片段实例，无工程位置。E02 换序仅预览文本顺序。
- E02/E03 均无授权媒体及词时。E01 的六源授权不跨样例使用。没有接入真实工程 head、回听、编辑或任务服务。正式接入前需重读可信工程和完整绑定并独立检查授权。

## 复跑记录

2026-12-17 本机 Node 默认 48 项通过。启用 E01、恢复、字幕历史、试渲染及 AI 组对照后 56 项通过。另跑 adb619e 的 test_session_probe.py 共 8 项通过。时间边界检查与三入口构建通过。浏览器执行 [manual-check.js](manual-check.js) 通过六种视图与主题组合、四次冲突、两次旧按钮拒绝、15 次手动送达（9 次拒绝）。资源记录中 API 和 E01 manifest 请求共 0 次。

```powershell
node docs/frontend/check.mjs
npm --prefix docs/frontend/m1 test
npm --prefix docs/frontend/m1 run build
# 可选，兄弟工作区 ai-director 需含 adb619e 的 manual、editor_probe、session_probe 脚本
$env:FP_REVIEW_PYTHON=(Get-Command python).Source
node --experimental-strip-types --test docs/frontend/m1/manual.test.mjs
```

浏览器复验可在上述页面的开发者控制台运行 manual-check.js 全文。脚本清空该页的合成草稿，执行页面按钮并断言焦点、文本、顺序、状态和请求记录。未重跑 E01 数据库联调。
