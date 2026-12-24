#!/usr/bin/env python3
"""Render .smcl logs to Results-window PNGs and compare SMCL text with .log files.

Modes (selected by flags; --check-log and --to-text take precedence over PNG output):
  default          Render PNG images from a .smcl file using Pillow.
  --plan FILE      Render one PNG per JSON item (JSON list or {"items": [...]}).
  --check-log FILE Compare logical lines of the .smcl with a plain-text .log file.
  --to-text PATH   Write plain text to PATH ('-' writes to stdout).

PNG rendering requires SMCL control markup in the input; inputs without control
markup exit with code 2 and create no files. The monospace font file is read from
--font (default: DejaVuSansMono.ttf in the working directory); missing files exit
with code 2.

Plan item fields for --plan are specified in ../notes/stata-batch-and-screenshots.md.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import difflib
import json
import os
from pathlib import Path
import re
import sys
import unicodedata

LINESIZE = 79
C_GLYPHS = {
    "|": "v", "-": "h", "=": "h", "+": "cross",
    "TT": "tee_top", "BT": "tee_bot", "LT": "tee_left", "RT": "tee_right",
    "TLC": "corner_tl", "TRC": "corner_tr", "BLC": "corner_bl", "BRC": "corner_br",
}
C_TEXT = {
    "v": "|", "h": "-", "cross": "+", "tee_top": "-", "tee_bot": "-",
    "tee_left": "|", "tee_right": "|", "corner_tl": "+", "corner_tr": "+",
    "corner_bl": "+", "corner_br": "+",
}
SPECIAL = {
    "!a": "α", "!b": "β", "!c": "χ", "!d": "δ", "!e": "≤", "!g": "≥",
    "!p": "π", "!m": "μ", "!s": "σ", "!r": "→", "!=": "≠",
    "!t": "τ", "!l": "λ", "!L": "≤", "!G": "≥", "!~": "~",
}


# ---------------------------------------------------------------------------
# SMCL stream parser
# ---------------------------------------------------------------------------

class Line:
    __slots__ = ("cells", "rules")

    def __init__(self):
        self.cells: dict[int, tuple[str, bool, bool, bool] | None] = {}
        self.rules: dict[int, str] = {}

    def is_blank(self) -> bool:
        if self.rules:
            return False
        return not "".join(c[0] for c in self.cells.values() if c).strip()

    def text(self) -> str:
        if not self.cells and not self.rules:
            return ""
        mx = max(list(self.cells) + list(self.rules) + [-1])
        out = []
        for i in range(mx + 1):
            if i in self.rules:
                out.append(C_TEXT.get(self.rules[i], " "))
            elif i in self.cells:
                if self.cells[i] is not None:
                    out.append(self.cells[i][0])
            else:
                out.append(" ")
        return "".join(out).rstrip()


def _brace_end(s: str, start: int) -> int:
    depth = 0
    for k in range(start, len(s)):
        if s[k] == "{":
            depth += 1
        elif s[k] == "}":
            depth -= 1
            if depth == 0:
                return k
    return len(s) - 1


P_TAGS = {
    "p": (0, 0, 0, 0),
    "pstd": (4, 4, 2, 0),
    "psee": (4, 13, 2, 0),
    "phang": (4, 8, 2, 0),
    "pmore": (8, 8, 2, 0),
    "pin": (8, 8, 2, 0),
    "phang2": (8, 12, 2, 0),
    "pmore2": (12, 12, 2, 0),
    "pin2": (12, 12, 2, 0),
    "phang3": (12, 16, 2, 0),
    "pmore3": (16, 16, 2, 0),
    "pin3": (16, 16, 2, 0),
}


class SmclParser:
    def __init__(self, src: str):
        self.src = src
        self.lines = [Line()]
        self.line = self.lines[0]
        self.col = 0
        self.bold = False
        self.italic = False
        self.in_p = False
        self.p_params = (0, 0, 0, 0)
        self.p_buf: list[tuple[str, bool, bool, bool] | None] = []
        self.after_p_end = False

    def newline(self):
        self.line = Line()
        self.lines.append(self.line)
        self.col = 0

    def _place(self, ch: str):
        wide = unicodedata.east_asian_width(ch) in ("W", "F")
        self.line.cells[self.col] = (ch, self.bold, self.italic, wide)
        if wide:
            self.line.cells[self.col + 1] = None
        self.col += 2 if wide else 1

    def emit(self, ch: str):
        if ch == "\r":
            return
        if ch == "\n":
            if self.in_p:
                if self.p_buf and self.p_buf[-1] is not None and self.p_buf[-1][0] not in ("\n", "\x00"):
                    self.p_buf.append(("\x00", "soft", False, False))
                return
            if self.after_p_end:
                self.after_p_end = False
                return
            self.newline()
            return
        self.after_p_end = False
        if self.in_p:
            wide = unicodedata.east_asian_width(ch) in ("W", "F")
            self.p_buf.append((ch, self.bold, self.italic, wide))
            if wide:
                self.p_buf.append(None)
            return
        self._place(ch)

    def flush_p(self):
        ind1, indn, rmar, pwidth = self.p_params
        width = max(10, (pwidth if pwidth > 0 else LINESIZE) - rmar)
        buf, self.p_buf, self.in_p = self.p_buf, [], False

        segments: list[list] = [[]]
        for it in buf:
            if it is not None and it[0] == "\n":
                segments.append([])
            else:
                segments[-1].append(it)

        def char_w(it) -> int:
            return 2 if it[3] else 1

        def write_line(indent: str, items: list):
            for ch in indent:
                self._place(ch)
            for it in items:
                ch, b, it_flag, _w = it
                sb, si2 = self.bold, self.italic
                self.bold, self.italic = b, it_flag
                self._place(ch)
                self.bold, self.italic = sb, si2
            self.newline()

        for si, seg in enumerate(segments):
            # Tokenize into ('fix', n) explicit spaces, ('soft', 1) collapsible spaces, and ('word', [chars])
            toks: list[tuple] = []
            cur: list = []
            for it in seg:
                if it is None:
                    continue
                if it[0] == "\x00" and it[1] == "fix":
                    if cur:
                        toks.append(("word", cur)); cur = []
                    if toks and toks[-1][0] == "fix":
                        toks[-1] = ("fix", toks[-1][1] + 1)
                    else:
                        toks.append(("fix", 1))
                elif it[0] in (" ", "\x00"):
                    if cur:
                        toks.append(("word", cur)); cur = []
                    if toks and toks[-1][0] == "soft":
                        continue  # merge consecutive collapsible spaces into one logical space
                    toks.append(("soft", 1))
                else:
                    cur.append(it)
            if cur:
                toks.append(("word", cur))

            ind_txt = " " * (ind1 if si == 0 else indn)
            cur_items: list = []
            cur_w = len(ind_txt)
            has_word = False
            pending_soft = False

            for kind, payload in toks:
                if kind == "fix":
                    cur_items.extend([(" ", False, False, False)] * payload)
                    cur_w += payload
                elif kind == "soft":
                    if has_word:
                        pending_soft = True
                else:
                    ww = sum(char_w(it) for it in payload)
                    sp_w = 1 if (pending_soft and has_word) else 0
                    if has_word and cur_w + sp_w + ww > width:
                        write_line(ind_txt, cur_items)
                        ind_txt = " " * indn
                        cur_items, cur_w = [], len(ind_txt)
                        has_word, pending_soft = False, False
                    if pending_soft and has_word:
                        cur_items.append((" ", False, False, False))
                        cur_w += 1
                    for it in payload:
                        iw = char_w(it)
                        if cur_w + iw > width and cur_items:
                            write_line(ind_txt, cur_items)
                            ind_txt = " " * indn
                            cur_items, cur_w = [], len(ind_txt)
                            has_word = False
                        cur_items.append(it)
                        cur_w += iw
                        has_word = True
                    pending_soft = False
            write_line(ind_txt, cur_items)

        self.after_p_end = True

    def parse(self) -> list[Line]:
        s, i, n = self.src, 0, len(self.src)
        while i < n:
            if s[i] == "{":
                j = _brace_end(s, i)
                self.tag(s[i + 1:j])
                i = j + 1
            else:
                self.emit(s[i])
                i += 1
        if self.in_p:
            self.flush_p()
        return self.lines

    def inline(self, s: str):
        k = 0
        while k < len(s):
            if s[k] == "{":
                j = _brace_end(s, k)
                self.tag(s[k + 1:j])
                k = j + 1
            else:
                self.emit(s[k])
                k += 1

    def with_style(self, bold=None, italic=None, content: str = ""):
        save = (self.bold, self.italic)
        if bold is not None:
            self.bold = bold
        if italic is not None:
            self.italic = italic
        if content:
            self.inline(content)
        self.bold, self.italic = save

    def capture(self, content: str):
        saved = (dict(self.line.cells), dict(self.line.rules), self.col, self.bold, self.italic)
        self.line.cells, self.line.rules, self.col = {}, {}, 0
        self.inline(content)
        cells, rules, width = dict(self.line.cells), dict(self.line.rules), self.col
        self.line.cells, self.line.rules, self.col, self.bold, self.italic = saved
        return cells, rules, width

    def tag(self, body: str):
        pos = [x for x in (body.find(":"), body.find(" "), body.find("\t")) if x >= 0]
        if not pos:
            name, arg = body.strip(), None
        else:
            cut = min(pos)
            name = body[:cut]
            arg = body[cut + 1:] if body[cut] == ":" else body[cut + 1:].lstrip()

        if name in ("smcl", "ul", "sf"):
            return
        if name == "com":
            self.bold = True
        elif name == "res":
            if arg is None:
                self.bold = True
            else:
                self.with_style(bold=True, content=arg)
        elif name in ("txt", "text"):
            if arg is None:
                self.bold = False
            else:
                self.with_style(bold=False, content=arg)
        elif name == "bf":
            if arg is None:
                self.bold = True
            else:
                self.with_style(bold=True, content=arg)
        elif name == "it":
            if arg is None:
                self.italic = True
            else:
                self.with_style(italic=True, content=arg)
        elif name == "bind" and arg:
            self.inline(arg)
        elif name == "space":
            try:
                nsp = max(0, int((arg or "").strip()))
            except ValueError:
                nsp = 0
            for _ in range(nsp):
                if self.in_p:
                    self.p_buf.append(("\x00", "fix", False, False))
                else:
                    self._place(" ")
        elif name == "col":
            try:
                target = max(0, int((arg or "").strip()) - 1)
            except ValueError:
                target = self.col
            if self.in_p:
                cur_cols = sum(0 if it is None else (2 if it[3] else 1) for it in self.p_buf)
                for _ in range(max(0, target - cur_cols)):
                    self.p_buf.append(("\x00", "fix", False, False))
            else:
                self.col = max(self.col, target)
        elif name == "hline":
            try:
                cnt = int(arg.strip()) if arg and arg.strip() else max(1, LINESIZE - self.col)
            except ValueError:
                cnt = 1
            for k in range(cnt):
                self.line.rules[self.col + k] = "h"
            self.col += cnt
        elif name == "c":
            key = (arg or "").strip()
            kind = C_GLYPHS.get(key)
            if kind:
                self.line.rules[self.col] = kind
                self.col += 1
            elif key in ("-(", ")-"):
                self.emit("{" if key == "-(" else "}")
            else:
                for ch in (SPECIAL.get(key, key[1:]) if key.startswith("!") else key):
                    self.emit(ch)
        elif name in ("help", "helpb"):
            if arg is not None:
                label = arg.split(":", 1)[1] if ":" in arg else arg
                self.inline(label)
        elif name in ("ralign", "lalign") and arg:
            width_s, _, content = arg.partition(":")
            try:
                width = int(width_s.strip())
            except ValueError:
                return
            cells, rules, w = self.capture(content)
            shift = width - w if name == "ralign" else 0
            base = self.col
            for c, cell in cells.items():
                self.line.cells[base + c + shift] = cell
            for c, kind in rules.items():
                self.line.rules[base + c + shift] = kind
            self.col = base + width
        elif name in P_TAGS:
            if self.in_p:
                self.flush_p()
            self.bold = False
            self.italic = False
            ind1, indn, rmar, pw = P_TAGS[name]
            if name == "p" and arg:
                nums = []
                for tok in arg.replace(",", " ").split()[:4]:
                    try:
                        nums.append(max(0, int(tok)))
                    except ValueError:
                        nums.append(0)
                while len(nums) < 4:
                    nums.append(0)
                ind1, indn, rmar, pw = nums
            self.p_params = (ind1, indn, rmar, pw)
            self.in_p = True
            self.p_buf = []
            self.after_p_end = False
        elif name == "p_end":
            if self.in_p:
                self.flush_p()
            self.bold = False
            self.italic = False
        elif name == "break":
            if self.in_p:
                self.p_buf.append(("\n", False, False, False))
            else:
                self.newline()
        # Generic tags ({.-}, {hi}, {err}): render inline content if present
        elif arg:
            self.inline(arg)


def is_smcl_raw(raw: str) -> bool:
    head = raw[:6000].lower()
    return any(tok in head for tok in ("{smcl}", "{com}", "{res}", "{txt}", "{hline", "{c |"))


def parse_smcl(path: Path) -> list[Line]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    if not is_smcl_raw(raw):
        raise ValueError(f"Not an SMCL log (no SMCL control markup): {path}")
    return SmclParser(raw).parse()


def lines_to_text(lines: list[Line]) -> str:
    return "\n".join(l.text() for l in lines)


# ---------------------------------------------------------------------------
# Log header filtering and section/unit segmentation
# ---------------------------------------------------------------------------

LOG_META = re.compile(r"^\s*(name|log|log type|opened on|closed on)\s*:")
LOGCMD = re.compile(r"^\.\s*(?:capture\s+)?log\s+(?:using|close)\b", re.I)
COMMENT = re.compile(r"^\.\s*\*")
BARE_DOT = re.compile(r"^\.\s*$")
BLOCK_TAG = re.compile(r"^\.\s*\*\s*\[(?:block|section)\]\s*(.*?)\s*\*?\s*$", re.I)
FENCE = re.compile(r"^\.\s*\*\s*[-=]{10,}\s*\*?\s*$")
EQ_HEAD = re.compile(r"^\.\s*\*\s*={4,}\s*(.+?)\s*=*\s*\*?\s*$")


def strip_log_meta(lines: list[str]) -> list[str]:
    out = []
    for ln in lines:
        t = ln.rstrip()
        if LOG_META.match(t) or LOGCMD.match(t) or t.strip() == "end of do-file":
            continue
        if re.match(r"^\.\s*do\s+\S+\.do\s*$", t):
            continue
        out.append(t)
    while out and not out[0].strip():
        out.pop(0)
    while out and not out[-1].strip():
        out.pop()
    return out


@dataclass
class Unit:
    command: str
    lines: list[Line]

    def has_output(self) -> bool:
        return any(l.text().strip() for l in self.lines[1:])


@dataclass
class Section:
    index: int
    title: str
    units: list[Unit]


def split_units(lines: list[Line]) -> list[Unit]:
    groups: list[list[Line]] = []
    cur: list[Line] = []
    for ln in lines:
        t = ln.text()
        if COMMENT.match(t) or BARE_DOT.match(t):
            continue
        if t.startswith(". "):
            if cur:
                groups.append(cur)
            cur = [ln]
        else:
            cur.append(ln)
    if cur:
        groups.append(cur)

    units: list[Unit] = []
    for g in groups:
        cmd = g[0].text()[2:].strip() if g[0].text().startswith(". ") else ""
        body = g[1:] if cmd else g
        rest = list(body)
        while rest and rest[0].text().startswith("> "):
            cmd = (cmd + " " + rest[0].text()[2:].strip()).strip()
            rest = rest[1:]
        a, b = 0, len(g)
        while a < b and g[a].is_blank():
            a += 1
        while b > a and g[b - 1].is_blank():
            b -= 1
        if b > a:
            units.append(Unit(command=cmd, lines=g[a:b]))
    return units


def parse_sections(lines: list[Line], include_prelude: bool = False) -> list[Section]:
    cleaned = [ln for ln in lines if not (LOG_META.match(ln.text()) or LOGCMD.match(ln.text()) or ln.text().strip() == "end of do-file")]

    # 1) Explicit * [block] Name markers
    if any(BLOCK_TAG.match(ln.text()) for ln in cleaned):
        raw_secs: list[tuple[str, list[Line]]] = []
        cur_title, cur = None, []
        pre: list[Line] = []
        for ln in cleaned:
            t = ln.text()
            m = BLOCK_TAG.match(t)
            if m:
                if cur_title is not None:
                    raw_secs.append((cur_title, cur))
                elif include_prelude and pre:
                    raw_secs.append(("Prelude", pre))
                cur_title, cur, pre = m.group(1).strip(), [], []
            elif COMMENT.match(t) or BARE_DOT.match(t):
                continue
            else:
                (pre if cur_title is None else cur).append(ln)
        if cur_title is not None:
            raw_secs.append((cur_title, cur))
        out = []
        for title, seg in raw_secs:
            us = split_units(seg)
            # Retain sections with at least one non-silent unit and number them from 1.
            if us and any(u.has_output() for u in us):
                out.append(Section(len(out) + 1, title, us))
        return out

    # 2) Comment banners (3-line fences or ==== Title ====)
    raw_secs = []
    cur_title, cur = None, []
    in_head, pend_title = False, None

    def flush():
        nonlocal cur, cur_title, pend_title
        if cur or cur_title is not None:
            raw_secs.append((cur_title, cur))
        cur, cur_title, pend_title = [], None, None

    for ln in cleaned:
        t = ln.text()
        if FENCE.match(t):
            if not in_head:
                flush()
                in_head = True
            else:
                cur_title = pend_title or cur_title
                in_head = False
            continue
        meq = EQ_HEAD.match(t)
        if meq and not FENCE.match(t):
            flush()
            cur_title = meq.group(1).strip(" =")
            in_head = False
            continue
        if COMMENT.match(t) or BARE_DOT.match(t):
            if in_head and pend_title is None:
                inner = re.sub(r"^\.\s*\*\s*", "", t).strip()
                if inner and not inner.lower().startswith(("expect:", "note:")):
                    pend_title = inner
            continue
        if in_head:
            in_head = False
            cur_title = pend_title or cur_title
        cur.append(ln)
    flush()

    raw_secs = [(t, seg) for t, seg in raw_secs if any(not x.is_blank() for x in seg)]
    if len(raw_secs) > 1 and raw_secs[0][0] is None and not include_prelude:
        raw_secs = raw_secs[1:]
    out = []
    for title, seg in raw_secs:
        us = split_units(seg)
        if us and any(u.has_output() for u in us):
            out.append(Section(len(out) + 1, title or f"Section {len(out) + 1}", us))
    return out


# ---------------------------------------------------------------------------
# Pillow renderer (drawn SMCL rules, monospace font)
# ---------------------------------------------------------------------------

class FontNotFoundError(Exception):
    pass


class PlanError(Exception):
    pass


class Renderer:
    def __init__(self, font_px: int = 27, canvas_width: int = 0, font_path: str | None = None):
        from PIL import ImageFont
        self.font_px = font_px
        self.canvas_width = canvas_width
        self.line_h = round(font_px * 38 / 27)
        self.base_off = round(font_px * 23 / 27)
        self.rule_off = round(font_px * 14 / 27)
        self.rule_h = max(1, round(font_px * 2 / 27))
        self.bar_w = max(1, round(font_px * 3 / 27))
        self.stroke_bold = max(1, round(font_px / 27))

        rp = str(Path(font_path).expanduser()) if font_path else str(Path.cwd() / "DejaVuSansMono.ttf")
        bp = None
        if not os.path.isfile(rp) and not font_path and sys.platform.startswith("win"):
            win_consola = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "consola.ttf")
            if os.path.isfile(win_consola):
                rp = win_consola
                win_consolab = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "consolab.ttf")
                if os.path.isfile(win_consolab):
                    bp = win_consolab
        if not os.path.isfile(rp):
            raise FontNotFoundError(
                f"Font file not found: {rp}. Download DejaVuSansMono.ttf to the working directory "
                "or specify its path via --font."
            )
        if bp is None:
            bp_candidate = str(Path(rp).parent / (Path(rp).stem + "-Bold.ttf"))
            bp = bp_candidate if os.path.isfile(bp_candidate) else rp

        self.reg = ImageFont.truetype(rp, font_px, index=0)
        self.bold_font = ImageFont.truetype(bp, font_px, index=0) if bp != rp else self.reg
        self.has_bold_face = bp != rp
        self.pitch = self.reg.getlength("M")

    def font(self, bold: bool):
        return self.bold_font if bold else self.reg

    def render(self, lines: list[Line]):
        from PIL import Image, ImageDraw
        lines = list(lines)
        while lines and lines[0].is_blank():
            lines.pop(0)
        while lines and lines[-1].is_blank():
            lines.pop()
        max_col = 0
        for ln in lines:
            for c, cell in ln.cells.items():
                if cell is not None:
                    max_col = max(max_col, c + (2 if cell[3] else 1))
            for c in ln.rules:
                max_col = max(max_col, c + 1)
        w = max(self.canvas_width, round(21 + max_col * self.pitch + 28))
        h = max(1, 17 + len(lines) * self.line_h + 36)
        img = Image.new("RGB", (w, h), "white")
        d = ImageDraw.Draw(img)

        H_PART = {"h": "b", "cross": "b", "tee_top": "b", "tee_bot": "b", "tee_left": "r",
                  "tee_right": "l", "corner_tl": "r", "corner_bl": "r", "corner_tr": "l", "corner_br": "l"}
        V_PART = {"v": "b", "cross": "b", "tee_left": "b", "tee_right": "b", "tee_top": "d",
                  "corner_tl": "d", "corner_tr": "d", "tee_bot": "u", "corner_bl": "u", "corner_br": "u"}

        for idx, ln in enumerate(lines):
            y0 = 17 + idx * self.line_h
            base = y0 + self.base_off
            for col, cell in ln.cells.items():
                if not cell:
                    continue
                ch, b = cell[0], cell[1]
                if ch == " ":
                    continue
                x = 21 + col * self.pitch
                sw = self.stroke_bold if (b and not self.has_bold_face) else 0
                d.text((x, base), ch, font=self.font(b), fill="black", anchor="ls",
                       stroke_width=sw, stroke_fill="black")
            yc = y0 + self.rule_off
            for col, kind in ln.rules.items():
                x0 = 21 + col * self.pitch
                xc = x0 + self.pitch / 2
                hp = H_PART.get(kind)
                if hp:
                    xa = x0 if hp in ("b", "l") else xc
                    xb = x0 + self.pitch if hp in ("b", "r") else xc
                    d.rectangle([xa, yc - self.rule_h / 2, xb, yc + self.rule_h / 2 - 1], fill="black")
                vp = V_PART.get(kind)
                if vp:
                    ya = y0 if vp in ("b", "u") else yc
                    yb = y0 + self.line_h if vp in ("b", "d") else yc
                    d.rectangle([xc - self.bar_w / 2, ya, xc + self.bar_w / 2 - 1, yb], fill="black")
        return img


# ---------------------------------------------------------------------------
# Logical-line comparison between .smcl and plain-text .log
# ---------------------------------------------------------------------------

def logical_lines_from_text(lines: list[str], plain_batch_log: bool) -> list[str]:
    if plain_batch_log:
        s_idx = 0
        for i, ln in enumerate(lines):
            if re.match(r"^\s*\.\s*(?:capture\s+)?log\s+using\b", ln, flags=re.I):
                s_idx = i + 1
        e_idx = len(lines)
        for i in range(s_idx, len(lines)):
            if re.match(r"^\s*\.\s*(?:capture\s+)?log\s+close\b", lines[i], flags=re.I):
                e_idx = i
                break
        seg = lines[s_idx:e_idx]
        for k, l in enumerate(seg[:30]):
            if "opened on:" in l:
                seg = seg[k + 1:]
                break
        while seg and (not seg[0].strip() or re.fullmatch(r"[-\s]+", seg[0])
                       or re.match(r"^\s*\(file .* not found\)\s*$", seg[0])):
            seg = seg[1:]
        src_lines = seg
    else:
        src_lines = strip_log_meta(lines)

    merged: list[str] = []
    for ln in src_lines:
        s = ln.rstrip("\r\n").rstrip()
        t = s.strip()
        if t.startswith("> ") and merged:
            if merged[-1].rstrip().endswith("///"):
                merged[-1] = merged[-1].rstrip() + " " + t[2:].strip()
            else:
                merged[-1] = merged[-1].rstrip() + t[2:]
        else:
            merged.append(s)

    out = []
    for x in strip_log_meta(merged):
        t = x.strip()
        if not t or (("-" in t or "=" in t) and re.fullmatch(r"[-+|=\s]+", t)):
            continue
        out.append(re.sub(r"\s+", " ", t).replace("−", "-").replace("－", "-"))
    return out


def check_against_log(smcl_path: Path, log_path: Path) -> tuple[bool, str]:
    a = logical_lines_from_text(lines_to_text(parse_smcl(smcl_path)).splitlines(), False)
    l_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    b = logical_lines_from_text(l_lines, True)
    if a == b:
        return True, f"CHECK-LOG PASS: logical lines and line breaks match 1:1 ({len(a)} lines)."
    diff = list(difflib.unified_diff(a, b, fromfile="smcl_lines", tofile="log_lines", lineterm="", n=1))
    return False, "\n".join([f"CHECK-LOG FAIL: SMCL {len(a)} lines vs LOG {len(b)} lines", *diff[:40]])


# ---------------------------------------------------------------------------
# Selection helpers
# ---------------------------------------------------------------------------

def visible_units(sec: Section, only=None, cmds=None, keep_silent: bool = False) -> list[Unit]:
    if cmds:
        chosen, used = [], set()
        for c in cmds:
            for i, u in enumerate(sec.units):
                if i not in used and (u.command.strip() == c or u.command.strip().startswith(c + " ")):
                    chosen.append((i, u))
                    used.add(i)
                    break
            else:
                raise PlanError(f"command {c!r} not found in section {sec.title!r}; available: {[u.command for u in sec.units]}")
        chosen.sort(key=lambda x: x[0])
        return [u for _, u in chosen]
    pool = [u for u in sec.units if keep_silent or u.has_output()]
    if only:
        pool = [u for u in pool if any(s in u.command for s in only)]
    return pool


def join_units(units: list[Unit]) -> list[Line]:
    out: list[Line] = []
    for u in units:
        if out and not out[-1].is_blank():
            out.append(Line())
        out.extend(u.lines)
    return out


def chunk_units(units: list[Unit], max_lines: int) -> list[list[Unit]]:
    if max_lines <= 0:
        return [units] if units else []
    out, cur, n = [], [], 0
    for u in units:
        c = len(u.lines) + 1
        if cur and n + c > max_lines:
            out.append(cur)
            cur, n = [], 0
        cur.append(u)
        n += c
    if cur:
        out.append(cur)
    if len(out) >= 2:
        last_n = sum(len(u.lines) + 1 for u in out[-1])
        prev_n = sum(len(u.lines) + 1 for u in out[-2])
        if last_n < max_lines * 0.3 and prev_n + last_n <= max_lines * 1.25:
            out[-2].extend(out[-1])
            out.pop()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Render .smcl files to Results-window PNGs or compare SMCL text with .log text",
        epilog="Exit codes: 0=success, 1=log comparison or selection mismatch, 2=input, dependency or font error",
    )
    ap.add_argument("input", help="Input .smcl file (or input text file with --to-text)")
    ap.add_argument("-o", "--outdir", help="Output directory for PNG images (default: ./.stata_report_work/smcl_figs)")
    ap.add_argument("--plan", help="JSON plan file defining output images (one PNG per item)")
    ap.add_argument("--max-lines", type=int, default=45, help="Target line count per PNG when --plan is not used (default: 45)")
    ap.add_argument("--include-prelude", action="store_true", help="Include lines before the first section heading as a prelude section")
    ap.add_argument("--font", help="Monospace font file path (default: ./DejaVuSansMono.ttf in working directory)")
    ap.add_argument("--font-px", type=int, default=27, help="Font size in pixels (default: 27)")
    ap.add_argument("--canvas-width", type=int, default=0, help="Minimum canvas width in pixels (default: auto from content)")
    ap.add_argument("--check-log", help="Compare logical lines against a plain-text .log file")
    ap.add_argument("--to-text", help="Write plain text to PATH ('-' for stdout)")
    args = ap.parse_args()
    if args.font_px <= 0:
        ap.error("--font-px must be a positive integer")

    p = Path(args.input)
    if not p.is_file():
        print(f"ERROR: Input file not found: {p}", file=sys.stderr)
        return 2
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        print(f"ERROR: Cannot read input file: {e}", file=sys.stderr)
        return 2

    if args.check_log:
        lp = Path(args.check_log)
        if not lp.is_file():
            print(f"ERROR: Log file not found: {lp}", file=sys.stderr)
            return 2
        if not is_smcl_raw(raw):
            print(f"ERROR: Input lacks SMCL control markup (expected an .smcl file): {p}", file=sys.stderr)
            return 2
        try:
            ok, msg = check_against_log(p, lp)
        except OSError as e:
            print(f"ERROR: Cannot read log files: {e}", file=sys.stderr)
            return 2
        print(msg)
        return 0 if ok else 1

    if args.to_text:
        if is_smcl_raw(raw):
            text = lines_to_text(SmclParser(raw).parse())
            lines = strip_log_meta(text.splitlines())
        else:
            lines = strip_log_meta(raw.splitlines())
        out_txt = "\n".join(lines) + "\n"
        if args.to_text == "-":
            print(out_txt, end="")
        else:
            try:
                outp = Path(args.to_text)
                outp.parent.mkdir(parents=True, exist_ok=True)
                outp.write_text(out_txt, encoding="utf-8")
            except OSError as e:
                print(f"ERROR: Cannot write text file: {e}", file=sys.stderr)
                return 2
            print(f"TEXT: {outp.resolve()}")
        return 0

    if not is_smcl_raw(raw):
        print(f"ERROR: Input lacks SMCL control markup (expected an .smcl file): {p}", file=sys.stderr)
        return 2

    try:
        import PIL
    except ImportError:
        print("ERROR: Pillow is required for PNG rendering (pip install Pillow)", file=sys.stderr)
        return 2

    try:
        rnd = Renderer(font_px=args.font_px, canvas_width=args.canvas_width, font_path=args.font)
    except (FontNotFoundError, OSError, ImportError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    lines = SmclParser(raw).parse()
    sections = parse_sections(lines, include_prelude=args.include_prelude)
    outdir = Path(args.outdir or (Path.cwd() / ".stata_report_work" / "smcl_figs")).resolve()

    def pick_sections(item: dict, item_no: int) -> list[Section]:
        available = [(s.index, s.title) for s in sections]
        if item.get("match") is not None:
            if not isinstance(item["match"], str):
                raise PlanError(f"Plan item {item_no}: 'match' must be a string")
            q = item["match"].lower()
            hits = [s for s in sections if q in s.title.lower()]
            if len(hits) != 1:
                raise PlanError(f"Plan item {item_no}: match {item['match']!r} matched {len(hits)} sections "
                                f"({[(s.index, s.title) for s in hits]}); available: {available}")
            return hits
        if item.get("blocks") is not None and not isinstance(item["blocks"], list):
            raise PlanError(f"Plan item {item_no}: 'blocks' must be a list of integers")
        ids = item.get("blocks") or ([item["from"]] if "from" in item else [])
        if not ids:
            raise PlanError(f"Plan item {item_no} needs 'match' (title substring) or 'blocks' (1-based section numbers)")
        picked = []
        for bid in ids:
            if isinstance(bid, bool) or not isinstance(bid, int):
                raise PlanError(f"Plan item {item_no}: section index must be an integer: {bid!r}")
            bnum = bid
            hit = next((s for s in sections if s.index == bnum), None)
            if hit is None:
                raise PlanError(f"Plan item {item_no}: section {bid} not found; available: {available}")
            picked.append(hit)
        return picked

    try:
        jobs: list[tuple[str, list[Line], str, list[str], object, list[list[float]]]] = []
        if args.plan:
            try:
                raw_plan = json.loads(Path(args.plan).read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError, json.JSONDecodeError) as e:
                print(f"ERROR: Cannot read plan JSON: {e}", file=sys.stderr)
                return 2
            plan = raw_plan.get("items") if isinstance(raw_plan, dict) else raw_plan
            if not isinstance(plan, list):
                raise PlanError("Plan root must be a JSON list (or {'items': [...]})")
            seen_targets = set()
            manifest_target = (outdir / "manifest.json").resolve()
            for k, item in enumerate(plan, 1):
                if not isinstance(item, dict):
                    raise PlanError(f"Plan item {k} must be a JSON object")
                if not isinstance(item.get("keep_silent", False), bool):
                    raise PlanError(f"Plan item {k}: 'keep_silent' must be a boolean")
                picked = pick_sections(item, k)
                selected: list[Unit] = []
                for sec in picked:
                    only = item.get("only")
                    cmds = item.get("cmds")
                    if only is not None and (not isinstance(only, list) or not all(isinstance(s, str) for s in only)):
                        raise PlanError(f"Plan item {k}: 'only' must be a list of strings")
                    if cmds is not None and (not isinstance(cmds, list) or not all(isinstance(s, str) for s in cmds)):
                        raise PlanError(f"Plan item {k}: 'cmds' must be a list of strings")
                    selected.extend(visible_units(sec, only, cmds, bool(item.get("keep_silent", False))))
                if not selected:
                    raise PlanError(f"Plan item {k}: no commands selected after filters")
                if item.get("out") is not None and not isinstance(item["out"], str):
                    raise PlanError(f"Plan item {k}: 'out' must be a string")
                if item.get("title") is not None and not isinstance(item["title"], str):
                    raise PlanError(f"Plan item {k}: 'title' must be a string")
                raw_boxes = item.get("boxes") or []
                if not isinstance(raw_boxes, list):
                    raise PlanError(f"Plan item {k}: 'boxes' must be a list of [x0, y0, x1, y1] coordinates")
                boxes: list[list[float]] = []
                for b in raw_boxes:
                    if (
                        not isinstance(b, list)
                        or len(b) != 4
                        or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b)
                        or not (0.0 <= b[0] < b[2] <= 1.0 and 0.0 <= b[1] < b[3] <= 1.0)
                    ):
                        raise PlanError(f"Plan item {k}: invalid box {b!r} (expected normalized [x0, y0, x1, y1])")
                    boxes.append([float(v) for v in b])
                name = item.get("out") or f"fig_{k:02d}.png"
                target = (outdir / name).resolve()
                if target != outdir and not str(target).startswith(str(outdir) + os.sep):
                    raise PlanError(f"Plan item {k}: 'out' path is outside output directory: {name}")
                if target == outdir:
                    raise PlanError(f"Plan item {k}: 'out' must name a PNG file")
                if target == manifest_target:
                    raise PlanError(f"Plan item {k}: 'out' must not overwrite manifest.json")
                if target in seen_targets:
                    raise PlanError(f"Plan item {k}: duplicate 'out' path: {name}")
                seen_targets.add(target)
                title = item.get("title") or " + ".join(s.title for s in picked)
                sec_ids = picked[0].index if len(picked) == 1 else [s.index for s in picked]
                jobs.append((name, join_units(selected), title, [u.command for u in selected if u.command], sec_ids, boxes))
        else:
            for sec in sections:
                us = visible_units(sec)
                for ch in chunk_units(us, args.max_lines):
                    name = f"fig_{len(jobs) + 1:02d}.png"
                    jobs.append((name, join_units(ch), sec.title, [u.command for u in ch if u.command], sec.index, []))
        if not jobs:
            raise PlanError("No command output selected to render")
    except PlanError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    manifest = []
    try:
        from PIL import ImageDraw
        outdir.mkdir(parents=True, exist_ok=True)
        for name, lns, title, cmds, sec_ids, boxes in jobs:
            target = (outdir / name).resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            img = rnd.render(lns)
            w, h = img.size
            if boxes:
                draw = ImageDraw.Draw(img)
                for x0, y0, x1, y1 in boxes:
                    draw.rectangle([int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)], outline=(204, 24, 24), width=4)
            img.save(str(target), format="PNG")
            manifest.append({"file": name, "section_index": sec_ids, "title": title, "commands": cmds,
                             "width_px": w, "height_px": h, "aspect_ratio": round(h / w, 4)})
            print(f"PNG: {name} {w}x{h}")
        mpath = outdir / "manifest.json"
        mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, ImportError) as e:
        print(f"ERROR: Cannot write output files: {e}", file=sys.stderr)
        return 2
    print(f"MANIFEST: {mpath}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
