# Stata 运行与日志处理说明

## 1. `stata_batch.py` 运行行为

- 参数：`--exe` 指定 Stata 可执行文件路径；`--cwd` 指定工作目录（默认 `.do` 所在目录）；`--timeout` 指定超时秒数（默认 600，须大于 0）；`--list` 列出探测到的可执行文件并退出（找到时逐行输出路径并返回 `0`，未找到时输出 `NOTE:` 并返回 `2`）。显式 `--exe` 路径无效时输出 `ERROR:` 并返回 `2`。
- 可执行文件选择：仅发现一个候选时自动使用；发现多个候选且未指定 `--exe` 时返回退出码 `2` 并在错误输出中列出候选，也可通过 `--list` 主动查看，确认后用 `--exe` 指定。
- 临时包装脚本（wrapper）的行为：在 `log using` 行前补入 `capture log close`（若前 4 行内没有 `log close`），文件末尾补入 `capture log close`；wrapper 以无 BOM 的 UTF-8 编码写入，执行结束后删除该临时文件。
- 输出文件：
  - `<do文件名>.batch.log`：由包装脚本的批处理日志重命名得到，每次运行覆盖同名文件；
  - 用户 `.do` 内 `log using` 生成的 `.smcl` 或 `.log` 日志文件。
- 终端输出字段：
  - 标准输出：`LOG: <路径>`（当前运行中新增或更新的日志，`.smcl` 在前）、`BATCH_LOG: <路径>`（批处理日志路径）、`STATUS: OK`、`STATUS: FAILED` 或 `STATUS: TIMEOUT`；
  - 标准错误：错误明细与提示分别以 `ERROR: `、`NOTE: ` 前缀输出（如 `r()` 错误行及上下文、缺少结束标记、超时秒数、`.do` 内包含 `exit, STATA` 的提示）。
- 退出码定义：

| 退出码 | 含义 |
|---|---|
| 0 | 包装脚本生成的批处理日志包含 `end of do-file`，且全部相关日志中未发现 `r()` 错误行 |
| 1 | 日志中出现 `r()` 错误，或缺少 `end of do-file` 标记 |
| 2 | 未找到 Stata 可执行文件、`.do` 文件不存在、文件读写失败、参数有误或子进程启动失败 |
| 3 | 超过 `--timeout` 指定时间 |

## 2. 图形界面运行交接

标准探测与自定义路径确认均未获得可用 Stata、子进程启动失败（退出码 `2`）或选择手动运行时，按以下步骤交接：

1. 将 `.do` 文件放在数据所在目录，或在文件内设置 `cd`（路径使用正斜杠 `/`）。
2. `.do` 末尾省略 `exit, STATA`（该命令会终止 Stata 进程，使后续日志关闭命令失效）；需要 `.smcl` 文件时，在 `clear all` 之后写入 `log using "run.smcl", replace`（`.smcl` 后缀默认写入控制码）。
3. 用户在 Stata 图形界面的 Do-file 编辑器中整段运行（Windows `Ctrl+D`，macOS `Cmd+D`）。
4. 用户提供生成的日志文件路径后，继续报告编写与核对。

## 3. 结果图形的三种来源

| 来源 | 生成方式 | 适用场景 |
|---|---|---|
| Word 原生表格 | `python-docx` 写入估计值 | 任务要求以表格汇报或基准文档以表格为主 |
| Stata 图形文件 | `.do` 内 `graph export "name.png", width(2000) replace` | 趋势图、散点图、分布图等 `twoway`/`histogram` 图形（图形内容不写入文本日志） |
| 结果窗口截图 | `smcl_preview.py` 读取 `.smcl` 生成 PNG | 基准文档使用结果窗口截图或任务要求截图 |

## 4. `smcl_preview.py` 规格

### 输入与默认参数

- 生成 PNG 时，输入为包含排版控制码（如 `{com}`、`{hline`、`{c |}`）的 `.smcl` 文件。输入缺少控制码、缺少 `Pillow` 或缺少字体文件时返回退出码 `2` 并在标准错误输出 `ERROR: <原因>`，不创建输出目录。
- 输出目录由 `-o` 指定；默认使用当前工作目录下的 `.stata_report_work/smcl_figs/`。输入、字体与分块筛选检查通过后创建该目录；未选出含输出的命令单元或 plan 为空时返回退出码 `1` 并在标准错误输出 `ERROR: <原因>`。
- 字体文件：默认读取当前工作目录下的 `DejaVuSansMono.ttf`，也可通过 `--font <路径>` 指定其他等宽字体文件；同一目录下存在同词干的 `-Bold.ttf` 文件（如 `DejaVuSansMono-Bold.ttf`）时作为粗体加载，不存在时以描边方式加粗。缺少 `DejaVuSansMono.ttf` 时下载该文件到当前工作目录（或通过 `--font` 指定已下载路径）后重新运行。
- 字号与画布宽度：`--font-px` 指定字号像素数（默认 27，须为正整数，否则返回退出码 `2`）；`--canvas-width` 指定最小画布宽度像素数（默认 0，按内容宽度自动计算，大于内容宽度时取指定值）。
- 分块识别优先级：
  1. 单行注释标记 `* [block] 名称` 或 `* [section] 名称`；
  2. 三行横幅（`*---...` / 标题 / `*---...`）或单行 `* ==== 标题 ====`；
  3. 全文作为一个分块。
- 第一个标记或横幅之前的导入、声明等准备段默认跳过；指定 `--include-prelude` 时作为准备段分块保留。含至少一个输出命令单元的分块进入分块列表，从 `1` 开始连续编号。
- 每个分块内按 `. ` 命令回显划分命令单元，连续 `> ` 行以单个空格并回命令字符串。默认保留含输出行的命令单元；无输出命令单元（如 `quietly`）可通过 `--plan` 中的 `keep_silent: true` 或显式列入 `cmds` 保留。
- 未指定 `--plan` 时按 `--max-lines` 指定的目标行数（默认 45）在命令单元边界切分，保持单个命令的输出完整；末块行数少于目标行数的 30% 且合并后不超过目标行数的 1.25 倍时并入前一块。默认输出文件名为 `fig_01.png`、`fig_02.png`……

### 终端输出与 `manifest.json`

生成 PNG 时标准输出每张图打印一行 `PNG: <文件名> <宽>x<高>`，最后一行打印 `MANIFEST: <manifest.json 绝对路径>`。同时向输出目录写入 `manifest.json`（JSON 数组），每项字段：

| 字段 | 含义 |
|---|---|
| `file` | PNG 文件名 |
| `section_index` | 来源分块编号（跨块合并时为编号数组） |
| `title` | 分块标题或 plan 指定的标题 |
| `commands` | 图片内包含的命令字符串列表 |
| `width_px` / `height_px` | 像素宽与高 |
| `aspect_ratio` | `height_px / width_px`（高宽比，保留 4 位小数） |

### `--plan` 文件格式

`--plan` 接受 UTF-8 编码（可带 BOM）的 JSON 数组（或 `{"items": [...]}`），每个数组元素生成一张 PNG：

```json
[
  {"out": "fig01.png", "match": "Figure 1."},
  {"out": "merged.png", "blocks": [7, 8], "title": "诊断与检验"},
  {"out": "fig08.png", "match": "Outlier", "cmds": ["quietly gsort -absr", "list date sr in 1/3"]}
]
```

字段说明：

- `match`：分块标题的子串（不区分大小写），恰好匹配一个分块时选中；匹配数为 0 或大于 1 时返回退出码 `1`，并以 `ERROR:` 行列出候选分块编号与标题。例如 `Figure 1` 会同时匹配 `Figure 10`，此时写更完整的标题子串（如 `Figure 1.`）或改用 `blocks`。
- `blocks`：分块编号数组（1 起）；单块也可写 `"from": 序号`。与 `match` 二选一。分块不存在或选取后为空时返回退出码 `1`。
- `out`：输出目录下的 PNG 文件名（默认按序号命名为 `fig_01.png`、`fig_02.png`……），同一 plan 内解析后的输出路径不得重复；`title`：清单中记录的标题（默认取所选分块标题拼接）。
- `only`：命令子串数组，保留命令字符串包含任一子串的命令单元。
- `cmds`：命令字符串数组，按精确匹配（或命令前缀加空格）选取对应命令单元；显式列入 `cmds` 的无输出命令也会保留，同一字符串出现多次时依次匹配不同出现位置。指定的命令未找到时返回退出码 `1` 并列出可用命令。
- `keep_silent`：为 `true` 时保留无输出命令单元（默认 `false`）。
- `highlight`：字符串数组（默认 `[]`），每项在当前图片的全部结果行中恰好匹配一次，命令回显不参与匹配；为匹配文本绘制 `#FFFF00` 背景，范围覆盖所选字符列和完整行高。未匹配或多项匹配时字段校验失败，多项匹配时列出对应行号、列号与文本。
- 合并后查看 `aspect_ratio`；图片高度较大时可通过 `only`/`cmds` 调整筛选范围或减少合并分块数。plan 文件缺失或 JSON 语法错误返回退出码 `2`，plan 字段格式或筛选条件未满足时返回退出码 `1`。

### `--check-log` 与 `--to-text`

- `python "<SKILL_DIR>/scripts/smcl_preview.py" "run.smcl" --check-log "analysis.batch.log"`：
  - 首参数为同一次运行生成的 `.smcl`，`--check-log` 为对应的批处理纯文本 `.log`。两侧逻辑行一致时返回 `0` 并输出 `CHECK-LOG PASS: ...`，不一致时返回 `1` 并输出 `CHECK-LOG FAIL: ...` 及前 40 行 unified diff。首参数缺少 SMCL 控制码、日志文件不存在或路径有误时返回 `2`。
  - `.log` 侧窗口：截取最后一个 `log using` 命令回显之后、其后第一个 `log close` 命令回显之前的行，去除内层日志头（`opened on:` 及之前部分、后续空行、横线行）与 `(file ... not found)` 行。
  - `.smcl` 侧解析：按 SMCL 段落规则展开为文本行（`{p}` 段落内换行按段宽重排，`{p_end}` 结束段落，`{break}` 段内换行，宽字符占两列），并去除日志头行、`log using`/`log close` 行、`. do ...` 执行回显行与 `end of do-file`。
  - 两侧共同的逻辑行还原：`> ` 开头的续行并回上一行（上一行以 `///` 结尾时用单个空格连接，否则直接拼接 `> ` 之后的内容）；剔除空行和仅含 `-`/`=`/`+`/`|` 的制表线行；行内连续空白归一为单个空格；统一负号字符（`−`、`－` 转为 `-`）。
- `--to-text <路径>`（或 `-` 输出到 stdout）：导出去除日志头后的纯文本并返回退出码 `0`。写入文件时标准输出打印 `TEXT: <绝对路径>`；指定 `-` 时仅向标准输出打印文本本身。

## 5. 统计量导出与核对

核对关键估计量时，在 `.do` 的估计命令后导出机器可读文件，再用 Python 对照报告数值：

```stata
putexcel set model_stats.xlsx, replace
putexcel A1 = ("name") B1 = ("value")
putexcel A2 = ("N") B2 = (e(N))
putexcel D1 = matrix(e(b)), names
capture confirm scalar e(r2)
if !_rc putexcel A4 = ("r2") B4 = (e(r2))
capture confirm scalar e(r2_p)
if !_rc putexcel A5 = ("r2_p") B5 = (e(r2_p))
capture confirm scalar e(r2_w)
if !_rc putexcel A6 = ("r2_w") B6 = (e(r2_w))
```

- `putexcel` 同一行同时写入字符串常量与标量表达式时，标量表达式用括号包裹（如 `B2 = (e(N))`），避免 Stata 解析器将后续单元格标识符并入字符串运算而报 `r(111)`；矩阵写入使用 `= matrix(...)` 格式，外层不加括号。示例将矩阵放在 `D1` 起始的区域，避免覆盖 `A`/`B` 列的标量。
- 标量字段按模型选择：OLS 为 `e(r2)`，Logit/Probit 为 `e(r2_p)`，固定效应面板为 `e(r2_w)`；导出前用 `capture confirm scalar` 检查标量是否存在，仅在存在时写入，避免留下无值的标签。
- 返回 `r()` 结果的命令（如 `estat`、`test`）在运行下一条估计命令前，通过 `return list` 查看返回值并导出所需标量。
- Python 读取 `.xlsx` 需 `openpyxl`；比对时按报告保留的小数位四舍五入，`p=0.0000` 在正文中写为 `p<0.001`。
