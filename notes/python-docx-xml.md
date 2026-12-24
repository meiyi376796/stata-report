# python-docx 与 Word XML 参考

`docx_style.py measure -o <路径>` 导出的 JSON 文件作为样式参数来源。以下片段对应 Word XML 的机制与写法。

导出时解析 `docDefaults`、样式继承链与主题字体；未声明且无法继承的属性按默认值填入（如宋体、Times New Roman、12 磅），关键参数以基准文档实际格式为准。

`normal`、`heading1`、`heading2` 中的 `line_twips` 是 XML 中 `w:line` 的原值，其单位由 `line_rule` 决定：

- `line_rule` 为 `auto` 时，单位为 1/240 行（`240`、`276`、`360` 分别对应单倍、1.15 倍、1.5 倍行距），在 `python-docx` 中设 `p.paragraph_format.line_spacing = line_twips / 240`（浮点数）；未声明 `w:line` 时 `line_twips` 为 `240`，未声明 `w:lineRule` 时 `line_rule` 为 `auto`。
- `line_rule` 为 `exact` 或 `atLeast` 时，单位为缇（twips），设 `p.paragraph_format.line_spacing = Pt(line_twips / 20)`；`atLeast` 同时设 `p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.AT_LEAST`（`from docx.enum.text import WD_LINE_SPACING`）。

命令行输出约定：`measure` 在指定 `-o` 时打印 `PROFILE_JSON: <绝对路径>`，并逐行打印 `PAGE_TWIPS:`、`MARGINS_TWIPS(...):`、`NORMAL:`、`HEADING1:`、`HEADING2:`、`TABLE_STYLE:`、`FIGURE_WIDTH_EMU:`、`HIGHLIGHT:`、`SUPERSCRIPT_CITATIONS:`、`FOOTER_REF:` 摘要。`clean` 打印 `CLEAN: <绝对路径>` 与 `REMOVED_FONT_ATTRS: <数量>`。`check` 逐项打印 `ERROR: <问题>` 与 `NOTE: <提示>`，最后一行打印 `CHECK: PASS` 或 `CHECK: FAIL`。参数错误（含缺少输入路径）与 `measure`/`clean` 的输入读取、依赖或写入错误均返回退出码 `2`：前者在标准错误打印 `usage:` 信息，后者打印 `ERROR: <原因>`。`check` 发现问题、输入文件缺失或无法解析文档时返回退出码 `1`。

## 1. 字体与主题属性设置

`run.font.name` 设置 `w:ascii` 与 `w:hAnsi`，中文字体需显式设置 `w:eastAsia`；显式黑色覆盖 python-docx 默认 Heading 样式的主题颜色。

```python
from docx.shared import Pt, RGBColor
from docx.oxml.ns import qn

def style_run(r, ascii_font, east_font, pt, bold=None, color_hex="000000"):
    r.font.name = ascii_font
    r.font.size = Pt(pt)
    r.font.color.rgb = RGBColor.from_string(color_hex)
    if bold is not None:
        r.bold = bold
    rf = r._r.get_or_add_rPr().get_or_add_rFonts()
    rf.set(qn("w:ascii"), ascii_font)
    rf.set(qn("w:hAnsi"), ascii_font)
    rf.set(qn("w:eastAsia"), east_font)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        if qn(a) in rf.attrib:
            del rf.attrib[qn(a)]
```

`docx_style.py clean` 在文件级执行主题属性清理：

- 默认行为：清除 `document.xml`、`styles.xml`、页眉页脚 XML 中 `rFonts` 的 `asciiTheme`、`hAnsiTheme`、`eastAsiaTheme`、`cstheme` 属性；将样式表 `Heading1`–`Heading4`（按 `styleId` 或 `name` 识别）的 `w:color` 设为 `val="000000"` 并清除其他颜色属性（如 `themeColor`）。
- `--keep-heading-color`：保留标题样式现有颜色，主题字体属性清理照常执行；基准文档使用彩色标题时指定。
- 文件写入方式：在目标目录写入临时文件后原子替换输出路径，使用 lxml 保留命名空间前缀与 `mc:Ignorable`。

## 2. 首行缩进与表格内缩进

首行缩进同时写入 `w:firstLine`（缇）与 `w:firstLineChars`（字符数 × 100）；标题、图题与表格单元格段落设为 `0`。

```python
from docx.oxml.ns import qn

def set_indent(p, first_line, chars):
    pPr = p._p.get_or_add_pPr()
    ind = pPr.get_or_add_ind()
    ind.set(qn("w:firstLine"), str(first_line))
    ind.set(qn("w:firstLineChars"), str(chars))
    ind.attrib.pop(qn("w:hanging"), None)
    ind.attrib.pop(qn("w:hangingChars"), None)

# 正文：参数取自样式参数 JSON 的 normal.first_line_twips / normal.first_line_chars
# 标题、图题、表格单元格：set_indent(p, 0, 0)
```

## 3. 表格边框与跨页属性

新增或调整属性元素时按 OOXML 规定的子元素顺序插入。`clean --tables` 对所选表格设置的属性如下：

| 属性 | `three_line` | `grid` |
|---|---|---|
| 表级 `tblBorders` | 全部 `nil` | 全部 `nil` |
| 表级 `tblLayout` | `fixed` | `fixed` |
| 单元格 `tcBorders` | 首行 top `sz=12`、bottom `sz=6`；末行 bottom `sz=12`（仅 1 行时 bottom 为 `sz=12`）；左右 `nil` | 四边 `single`、`sz=4` |
| 行属性 | 全部 `cantSplit`；第 0 行 `tblHeader` | 同左 |
| 单元格段落 `keepNext` | 第 0 行启用；数据行 `w:val="0"` | 同左 |
| 单元格段落缩进 | `firstLine="0"`、`firstLineChars="0"` | 同左 |

- 默认作用于文档中的全部表格；指定 `--table-indices "1,3"` 时作用于 1 起的对应序号表格（与 `--tables` 一起使用）。
- 命令示例：

```bash
python "<SKILL_DIR>/scripts/docx_style.py" clean "报告.docx" --in-place --tables three_line --table-indices "1,2"
```

- `check` 默认检查文档完整性；另加 `--expect-table-style three_line|grid` 核对表边框布局，加 `--require-text` 核对指定文本是否存在。

## 4. 图片尺寸同步

修改图片宽度时同步更新 `wp:extent` 与 `pic` 内 `a:xfrm/a:ext` 的 `cx` 和 `cy`，保持高度与宽度之比等于原图像素高宽比：

```python
import json
from pathlib import Path
from PIL import Image

style_info = json.loads(Path("style.json").read_text(encoding="utf-8"))
with Image.open("fig1.png") as im:
    pw, ph = im.size

cx = style_info["figure_width_emu"]  # 为 null（基准无图片）或无样式参数文件时，设为按版心计算的 EMU 宽度
cy = round(ph / pw * cx)

inline = run._r.xpath(".//wp:inline")[0]
inline.extent.set("cx", str(cx))
inline.extent.set("cy", str(cy))
for aext in inline.xpath(".//a:xfrm/a:ext"):
    aext.set("cx", str(cx))
    aext.set("cy", str(cy))
```

`check` 读取 PNG、JPEG、GIF 与 BMP 的像素尺寸，分别核对 `wp:extent` 与 `a:xfrm/a:ext` 的宽高比；无法取得像素尺寸时输出 `NOTE:`。

图片段设置 `p.paragraph_format.keep_with_next = True`；图题位于图下方，表题位于表上方并设置 `keep_with_next = True`。

## 5. 公式与跨 run 文本替换

- 原生公式通过 `docx.oxml.parse_xml` 插入 OMML 元素：行内公式用 `<m:oMath>`，独立公式段用 `<m:oMathPara>`（命名空间 `http://schemas.openxmlformats.org/officeDocument/2006/math`）。
- 跨 run 文本替换：先合并段落内全部 `w:t` 文本定位起止偏移，再映射回对应 `w:t` 节点修改各自文本，保留各 run 的 `w:rPr` 格式；修改后的 `w:t` 设 `xml:space="preserve"`。

## 6. 三线表荧光笔高亮与文件占用容错

- 三线表中需要突出显示的关键统计量、P 值或最终假设判断，可在单元格 run 上同时设置加粗与黄色荧光笔高亮：

```python
from docx.enum.text import WD_COLOR_INDEX

run.bold = True
run.font.highlight_color = WD_COLOR_INDEX.YELLOW
```

- Windows 下若目标 `.docx` 正被 Word/WPS 打开，直接覆盖保存会触发 `PermissionError`。构建脚本应捕获该异常，提示用户关闭旧文件或自动写入带版本号的新文件名（如 `报告_v2.docx`），交付前再清理旧版。
