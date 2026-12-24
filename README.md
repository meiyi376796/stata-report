# stata-report

使用 Stata 执行计量分析并生成或修改实证报告的 Agent Skill。下文 `<SKILL_DIR>` 表示本文件所在目录的绝对路径。

## 环境要求与依赖

- Python 3.9 及以上；命令中的 `python` 指已安装依赖的解释器命令（部分环境为 `python3`）。
- 已安装并授权、支持批处理运行的 Stata。
- 依赖清单见 `<SKILL_DIR>/requirements.txt`，各命令的标准库与第三方依赖分工见 `SKILL.md` 的“依赖”小节。安装命令：

```bash
python -m pip install -r "<SKILL_DIR>/requirements.txt"
```

## 安装为技能

克隆到 Claude Code 个人技能目录并安装依赖：

```bash
git clone https://github.com/meiyi376796/stata-report.git ~/.claude/skills/stata-report
python -m pip install -r ~/.claude/skills/stata-report/requirements.txt
```

- 个人技能目录对所有项目生效；仅在单个项目使用时，克隆到 `<项目根目录>/.claude/skills/stata-report`。安装后在新的会话中加载，更新时在该目录执行 `git pull`。
- `SKILL.md` 的 `name` 为 `stata-report`，所在目录名须同为 `stata-report`。通过 GitHub 网页下载 ZIP 解压后的目录名为 `stata-report-<分支名>`（默认分支为 `main` 时即 `stata-report-main`），放入技能目录前重命名为 `stata-report`。
- 其他支持 Agent Skills 规范的工具按其技能目录约定放置本目录。

## 截图字体

渲染 PNG 的默认字体为当前工作目录下的 `DejaVuSansMono.ttf`（Windows 下缺失时自动回退到系统 `C:\Windows\Fonts\consola.ttf` 及其粗体 `consolab.ttf`），也可通过 `--font <路径>` 指定；同目录存在同词干的 `-Bold.ttf` 文件时作为粗体加载。在项目工作目录执行以下命令获取默认字体：

```bash
curl -L -o DejaVuSansMono.ttf https://cdn.jsdelivr.net/npm/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSansMono.ttf
curl -L -o DejaVuSansMono-Bold.ttf https://cdn.jsdelivr.net/npm/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSansMono-Bold.ttf
```

## 命令示例

以下命令在项目工作目录下执行（`analysis.do` 在 `clear all` 后包含 `log using "run.smcl", replace`）：

```bash
# Stata 批处理
python "<SKILL_DIR>/scripts/stata_batch.py" --list
python "<SKILL_DIR>/scripts/stata_batch.py" "analysis.do" --exe "可选的可执行文件路径"

# 样式参数导出与 Word 检查
python "<SKILL_DIR>/scripts/docx_style.py" measure "基准.docx" -o style.json
python "<SKILL_DIR>/scripts/docx_style.py" clean "报告.docx" --in-place
python "<SKILL_DIR>/scripts/docx_style.py" check "报告.docx"

# SMCL 截图与日志比对（--plan 支持 boxes 字段自动绘制红框标注）
python "<SKILL_DIR>/scripts/smcl_preview.py" "run.smcl" -o figs
python "<SKILL_DIR>/scripts/smcl_preview.py" "run.smcl" --check-log "analysis.batch.log"
python "<SKILL_DIR>/scripts/smcl_preview.py" "run.smcl" --to-text "run.txt"
```

Windows 下 `stata_batch.py --list` 除扫描 `Program Files` 标准目录外，还会自动解析开始菜单中的 `Stata*` 快捷方式（`.lnk`），以发现自定义安装路径。运行参数、退出码定义与输出字段见 `SKILL.md` 及 `notes/stata-batch-and-screenshots.md`、`notes/python-docx-xml.md`。

## 智能体调用示例

在会话中给出任务说明，例如：

```text
使用 stata-report 技能分析 data/shop_ad.csv 中广告投入对店铺销量的影响。参考 ref/基准报告.docx 的版式与写作风格，控制价格与促销变量，报告写入 output/报告.docx。
```

默认交付物与文件格式规范见 `SKILL.md`。

## 报告规范与重点标注

- **图表克制原则**：除非任务要求绘图或基准文档包含统计绘图，默认仅插入 Stata SMCL 结果窗口截图与 Word 原生三线表。
- **视觉重点标注**：核心 SMCL 截图可通过 `--plan` 的 `boxes` 字段自动加红框标出关键系数、统计量与 P 值；三线表关键指标与假设判断采用黄色荧光笔加粗高亮。
- **模拟与写作约束**：无现成数据需模拟时先确认课堂上机命令与案例量级；报告正文中避免 AI 视角元叙述与课件页码/命令编号指代，保持朴素克制的实证论文口吻。

## 目录结构

```
stata-report/
├── SKILL.md
├── README.md
├── LICENSE
├── requirements.txt
├── .gitignore
├── scripts/
│   ├── stata_batch.py
│   ├── smcl_preview.py
│   └── docx_style.py
└── notes/
    ├── stata-batch-and-screenshots.md
    └── python-docx-xml.md
```

## 许可证

MIT License，许可证文本见 `LICENSE`。
