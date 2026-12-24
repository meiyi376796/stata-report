---
name: stata-report
description: 基于 Stata 的计量实证分析技能。用于运行 do 文件、处理 Stata 日志与结果窗口截图、按任务要求与基准文档生成或修改 Word 实证报告、核对统计量。
---

# stata-report

下文 `<SKILL_DIR>` 表示本文件所在目录的绝对路径。脚本通过绝对路径调用；工作文件写入项目工作目录，`<SKILL_DIR>` 仅作为脚本与说明的只读来源。“任务要求”指用户指令与任务书文件中的规定。

## 优先级与约束

1. 执行优先级为 `任务要求 > 基准文档 > 默认值`。排版参数以基准文档的实测结果或任务要求为准。
2. 统计量与回归图形取自 Stata 实际执行结果或对给定数据的可复现计算；引用文献须真实可核验。
3. 任务提供数据文件时，以该数据作为分析输入。任务要求构建样本或允许模拟时，先向用户确认是否有课堂上机命令截图、案例结果表或示例数据量级；使用固定随机种子生成模拟数据，使 DGP 能自然复现课堂案例的核心计量对比现象（如控制变量前后的系数变化与残差诊断改善），在报告中注明数据为模拟生成并给出数据生成机制与随机种子，生成脚本保存在项目工作目录中。使用大语言模型生成问卷数据或对真实数据进行调整时，在报告中说明模型与生成参数或调整公式。任务要求真实数据但未提供数据且未允许模拟时，向用户请求数据文件或确认数据来源。
4. 任务要求或课程讲义限定方法范围时，依据讲义包含的命令与检验确定可用方法。提供讲义时，先提取文本与命令截图（图片中的命令查看原图核对）。第三方命令包在确认已安装且属于讲义许可范围后使用。

## 默认交付物

任务未另行指定交付文件与格式时，按以下默认规范交付：

- 最终交付目录仅保留两份文件：一份报告文稿（`.docx`）和一份数据文件（`.csv`）。`.do`、日志、脚本与中间图形保留在项目工作目录，不放入交付目录。
- 数据文件为 UTF-8 带 BOM 编码的 `.csv`，首行为英文变量名，其余为纯数据行，不含标题行或说明行。
- 原始数据的中文列名在分析副本中改为英文变量名（字母开头，仅含字母、数字与下划线），原始数据文件保持不变；报告中说明中英文变量名的对应关系。
- `.do` 脚本、变量名、变量标签与注释默认使用英文。Word 报告正文的语言与变量中文名称按任务要求与基准文档确定。

## 交付前检查

生成或修改 `.docx` 文件后，交付前运行以下命令：

```bash
python "<SKILL_DIR>/scripts/docx_style.py" clean "报告.docx" --in-place
python "<SKILL_DIR>/scripts/docx_style.py" check "报告.docx"
```

- `clean` 清除主题字体属性，并将样式表标题 1–4 的颜色设为显式黑色（基准文档为彩色标题时加 `--keep-heading-color`）；表格边框在指定 `--tables` 参数时调整。
- `check` 检查图片关系与宽高比、图表编号连续性与正文图号引用、Markdown 标记残留；退出码为 `1` 时修正后重新检查，退出码为 `2` 时修正命令参数。
- 统计量核对使用 Stata `putexcel` 或 `postfile` 导出的结果文件与报告数值对照，或对照 Stata 日志逐项核验。核对后通读报告全文与表格。

## Stata 执行方式

本机可执行 Stata 时运行批处理脚本：

```bash
python "<SKILL_DIR>/scripts/stata_batch.py" --list
python "<SKILL_DIR>/scripts/stata_batch.py" "analysis.do" --exe "可选的可执行文件路径"
```

- 退出码 `0` 表示批处理完成且日志无 `r()` 错误；`1` 表示存在 `r()` 错误或未完成批处理；`2` 表示未找到可执行文件或 `.do` 文件、文件读写失败、参数有误或子进程启动失败；`3` 表示超时。标准输出通过 `STATUS:`、`BATCH_LOG:` 和 `LOG:` 字段给出结果状态与日志路径。
- Stata 在发生 `r()` 错误时进程退出码仍可能为 `0`，执行状态以日志扫描结果为准。Windows 参数为 `/e`，macOS 与 Linux 参数为 `-b`。
- `stata_batch.py` 保留 `<do文件名>.batch.log`（纯文本日志）以及 `.do` 内 `log using` 指定的日志文件。需要结果窗口截图时，在 `.do` 的 `clear all` 之后设置 `log using "run.smcl", replace`，该后缀保存包含排版控制码的 SMCL 日志。
- 未找到 Stata 可执行文件或子进程启动失败（退出码 `2`）时，将 `.do` 文件交由用户在 Stata 图形界面中运行。`.do` 末尾省略 `exit, STATA`，以便文件末尾的日志关闭命令正常执行；用户运行完成后提供日志文件路径。

## 报告文档与图形来源

报告文档使用 `python-docx` 生成或修改。有基准文档时先导出样式参数文件：

```bash
python "<SKILL_DIR>/scripts/docx_style.py" measure "基准.docx" -o style.json
```

样式参数文件包含实测纸张、边距、字体字号、行距缩进、表格边框类型、图片宽度、高亮与上标引用字段。图表来源根据任务要求与基准文档选择：

- **默认克制原则**：除非任务明确要求绘图或基准文档包含统计绘图，否则默认仅插入 **Stata SMCL 结果窗口截图** 与 **Word 原生三线表**，不主动附加折线图、柱状图等额外统计图形；
- Word 原生表格（回归系数表、描述统计表、诊断与假设检验汇总表），关键数值与最终判断使用黄色荧光笔（`WD_COLOR_INDEX.YELLOW`）加粗高亮；
- `smcl_preview.py` 从 `.smcl` 文件生成的结果窗口截图，核心截图用红框标出关键系数、检验统计量、临界值或 P 值（可通过 `--plan` 的 `boxes` 字段直接绘制）；
- Stata `graph export "name.png", width(2000) replace` 导出的图形文件（仅在任务要求或基准文档包含统计图时使用）。

## 写作风格约束

- **禁止 AI 视角元叙述**：说明模拟数据时，只平实写明脚本名、随机种子、生成机制与样本用途，不复述任务书或本技能规则。
- **禁止课件页码与命令编号指代**：正文中不写“按第 X 讲第 Y 页”、“对应课堂命令 *6”等生硬指代，直接陈述计量方法、模型设定与检验逻辑。
- **保持朴素克制的实证论文口吻**：长短句自然交替，避免夸大修辞、三段式排比、高频连接套话与空泛的对策建议，结论聚焦实证发现与样本局限。

Word XML 特性：

- `run.font.name` 设置西文字体（`w:ascii`、`w:hAnsi`）；中文字体同时设置 `w:rFonts` 的 `w:eastAsia` 属性。主题字体属性（`asciiTheme` 等）优先级高于显式字体属性。
- 图片按宽度等比插入，即按图片原始像素比例计算高度；修改尺寸时同步更新 `wp:extent` 与 `a:ext` 的 `cx`、`cy`。
- 多页表格在表头行设置 `tblHeader` 并在表头段落设置 `keepNext` 以实现跨页重复标题；数据行段落的 `keepNext` 设置为 `w:val="0"`。

## 日志与截图工具

`smcl_preview.py` 从包含排版控制码的 `.smcl` 文件生成结果窗口 PNG（输入缺少控制码时返回退出码 `2`）。`.log` 为按固定宽度折行的纯文本日志，用于数值核对、通过 `--check-log` 逐行核对 `.smcl` 的逻辑行，或通过 `--to-text` 导出纯文本。

```bash
python "<SKILL_DIR>/scripts/smcl_preview.py" "run.smcl" -o figs
python "<SKILL_DIR>/scripts/smcl_preview.py" "run.smcl" --check-log "analysis.batch.log"
```

`--plan` 分块选择与合并规则、`manifest.json` 字段与统计量导出示例见 `notes/stata-batch-and-screenshots.md`；样式参数文件字段说明与 `python-docx` XML 写法见 `notes/python-docx-xml.md`。

## 依赖

- 仅标准库可运行的功能：`stata_batch.py`、`docx_style.py measure`、`docx_style.py check`、`smcl_preview.py --check-log`、`smcl_preview.py --to-text`。
- 第三方依赖：`docx_style.py clean` 需 `lxml`；报告编写需 `python-docx`（含 `lxml`）；`smcl_preview.py` 生成 PNG 需 `Pillow>=8.0` 与等宽字体文件（默认读取工作目录下的 `DejaVuSansMono.ttf`，或用 `--font` 指定路径）；Python 处理 `.xlsx` 按需安装 `openpyxl`（或在 Stata 中使用 `import excel`/`export excel`）。依赖清单见 `<SKILL_DIR>/requirements.txt`。
