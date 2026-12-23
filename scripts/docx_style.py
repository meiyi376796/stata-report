#!/usr/bin/env python3
"""Measure Word style parameters, normalize document XML, and verify integrity.

Subcommands:
  measure  Extract measured formatting parameters from a reference .docx as JSON.
           Read-only; standard library only. Exit code 0 on success.
  clean    Remove theme font attributes and set Heading 1-4 styles to explicit
           black (--keep-heading-color keeps existing colors). Adjust table
           borders when --tables is supplied. Requires lxml.
  check    Verify package/XML validity, image links and aspect ratios, figure and
           table caption numbering, prose figure references, and Markdown
           syntax patterns. Standard library only. Exit code 1 on failures.
"""
from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import posixpath
import re
import struct
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
LINE_VALS = {"single", "double", "thick", "dashed", "dotted"}

# OOXML child-element sequences used when adding or repositioning properties.
STYLE_ORDER = (
    "name", "aliases", "basedOn", "next", "link", "autoRedefine", "hidden",
    "uiPriority", "semiHidden", "unhideWhenUsed", "qFormat", "locked", "personal",
    "personalCompose", "personalReply", "rsid", "pPr", "rPr", "tblPr", "trPr",
    "tcPr", "tblStylePr",
)
RPR_ORDER = (
    "rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike",
    "dstrike", "outline", "shadow", "emboss", "imprint", "noProof", "snapToGrid",
    "vanish", "webHidden", "color", "spacing", "w", "kern", "position", "sz",
    "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign",
    "rtl", "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath",
)
TBLPR_ORDER = (
    "tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize",
    "tblStyleColBandSize", "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders",
    "shd", "tblLayout", "tblCellMar", "tblLook", "tblCaption", "tblDescription",
    "tblPrChange",
)
TCPR_ORDER = (
    "cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd",
    "noWrap", "tcMar", "textDirection", "tcFitText", "vAlign", "hideMark",
    "headers", "cellIns", "cellDel", "cellMerge", "tcPrChange",
)
TRPR_ORDER = (
    "cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter",
    "cantSplit", "trHeight", "tblHeader", "tblCellSpacing", "jc", "hidden",
    "ins", "del", "trPrChange",
)
PPR_ORDER = (
    "pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl",
    "numPr", "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens",
    "kinsoku", "wordWrap", "overflowPunct", "topLinePunct", "autoSpaceDE",
    "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid", "spacing", "ind",
    "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc", "textDirection",
    "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr",
    "sectPr", "pPrChange",
)
TBL_BORDERS_ORDER = ("top", "left", "start", "bottom", "right", "end", "insideH", "insideV")
TC_BORDERS_ORDER = ("top", "left", "start", "bottom", "right", "end", "tl2br", "tr2bl")


def wattr(el, name: str):
    return el.get(W + name) if el is not None else None


def onoff(el) -> bool:
    return el is not None and el.get(W + "val") not in ("0", "false", "off")


# ---------------------------------------------------------------------------
# measure
# ---------------------------------------------------------------------------

def style_map(styles) -> dict[str, object]:
    if styles is None:
        return {}
    return {s.get(W + "styleId"): s for s in styles.findall(f"{W}style")}


def style_chain(smap: dict, sid: str | None) -> list:
    chain, cur, seen = [], sid, set()
    while cur and cur not in seen and cur in smap:
        seen.add(cur)
        st = smap[cur]
        chain.append(st)
        b = st.find(f"{W}basedOn")
        cur = wattr(b, "val")
    return list(reversed(chain))


def theme_font_map(theme, east_asia_lang: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if theme is None:
        return out
    scheme = theme.find(f".//{A}fontScheme")
    if scheme is None:
        return out
    lang = (east_asia_lang or "").lower()
    script = next((s for prefix, s in (("zh-tw", "Hant"), ("zh-hk", "Hant"), ("zh-mo", "Hant"),
                                      ("zh", "Hans"), ("ja", "Jpan"), ("ko", "Hang"))
                   if lang.startswith(prefix)), "Hans")
    for level in ("major", "minor"):
        fonts = scheme.find(f"{A}{level}Font")
        if fonts is None:
            continue
        latin = fonts.find(f"{A}latin")
        latin_name = latin.get("typeface") if latin is not None else ""
        if latin_name:
            out[f"{level}HAnsi"] = latin_name
            out[f"{level}Ascii"] = latin_name
        east = fonts.find(f"{A}ea")
        east_name = east.get("typeface") if east is not None else ""
        if not east_name:
            candidates = [e for e in fonts.findall(f"{A}font") if e.get("script") == script]
            if not candidates and script != "Hans":
                candidates = [e for e in fonts.findall(f"{A}font") if e.get("script") == "Hans"]
            east_name = candidates[0].get("typeface", "") if candidates else ""
        if east_name:
            out[f"{level}EastAsia"] = east_name
        complex_font = fonts.find(f"{A}cs")
        complex_name = complex_font.get("typeface") if complex_font is not None else ""
        if complex_name:
            out[f"{level}Bidi"] = complex_name
    return out


def effective(smap: dict, sid: str, p=None, defaults=None, theme_map=None) -> dict:
    sz, fonts, bold, color = None, {}, None, None
    theme_map = theme_map or {}
    sp, ind, jc = {}, {}, None

    def rpr(r):
        nonlocal sz, bold, color
        if r is None:
            return
        z = r.find(f"{W}sz")
        if z is not None and wattr(z, "val"):
            sz = int(wattr(z, "val"))
        rf = r.find(f"{W}rFonts")
        if rf is not None:
            for k in ("ascii", "eastAsia", "hAnsi"):
                if wattr(rf, k):
                    fonts[k] = wattr(rf, k)
                theme_name = wattr(rf, f"{k}Theme")
                if theme_name in theme_map:
                    fonts[k] = theme_map[theme_name]
        b = r.find(f"{W}b")
        if b is not None:
            bold = onoff(b)
        c = r.find(f"{W}color")
        if c is not None and wattr(c, "val"):
            color = wattr(c, "val")

    def ppr(pr):
        nonlocal jc
        if pr is None:
            return
        s = pr.find(f"{W}spacing")
        if s is not None:
            for k in ("before", "after", "line"):
                if wattr(s, k) is not None:
                    try:
                        sp[k] = int(wattr(s, k))
                    except ValueError:
                        pass
            if wattr(s, "lineRule") is not None:
                sp["lineRule"] = wattr(s, "lineRule")
        i = pr.find(f"{W}ind")
        if i is not None:
            for k in ("firstLine", "firstLineChars"):
                if wattr(i, k) is not None:
                    ind[k] = int(wattr(i, k))
        j = pr.find(f"{W}jc")
        if j is not None:
            jc = wattr(j, "val")

    if defaults is not None:
        rpr(defaults.find(f"{W}rPrDefault/{W}rPr"))
        ppr(defaults.find(f"{W}pPrDefault/{W}pPr"))
    for st in style_chain(smap, sid):
        rpr(st.find(f"{W}rPr"))
        ppr(st.find(f"{W}pPr"))
    if p is not None:
        ppr(p.find(f"{W}pPr"))
        for r in p.iter(f"{W}r"):
            if "".join(t.text or "" for t in r.iter(f"{W}t")).strip():
                rpr(r.find(f"{W}rPr"))
                break
    return {"sz_half_pt": sz, "fonts": fonts, "bold": bold, "color": color, "spacing": sp, "ind": ind, "jc": jc}


def style_tbl_borders(smap: dict, tbl_style_id: str | None) -> dict:
    out: dict[str, str] = {}
    for st in style_chain(smap, tbl_style_id):
        tb = st.find(f"{W}tblPr/{W}tblBorders")
        if tb is not None:
            for side in ("top", "bottom", "left", "right", "start", "end", "insideV", "insideH"):
                e = tb.find(f"{W}{side}")
                if e is not None and wattr(e, "val"):
                    out[side] = wattr(e, "val")
    return out


def table_verticals(tbl, smap: dict) -> bool:
    tblPr = tbl.find(f"{W}tblPr")
    st_el = tblPr.find(f"{W}tblStyle") if tblPr is not None else None
    eff = style_tbl_borders(smap, wattr(st_el, "val"))
    tb = tblPr.find(f"{W}tblBorders") if tblPr is not None else None
    if tb is not None:
        for side in ("left", "right", "start", "end", "insideV"):
            e = tb.find(f"{W}{side}")
            if e is not None and wattr(e, "val"):
                eff[side] = wattr(e, "val")
    cells = list(tbl.iter(f"{W}tc"))
    for tc in cells:
        tcb = tc.find(f"{W}tcPr/{W}tcBorders")
        for side in ("left", "right", "start", "end"):
            e = tcb.find(f"{W}{side}") if tcb is not None else None
            if e is not None and wattr(e, "val") in LINE_VALS:
                return True
    side_names = ("left", "right", "start", "end")
    tbl_v = any(eff.get(s) in LINE_VALS for s in side_names + ("insideV",))
    side_v = any(eff.get(s) in LINE_VALS for s in side_names)
    if side_v and cells:
        # Treat side borders as absent when every cell overrides each declared side with nil.
        all_nil = True
        for tc in cells:
            tcb = tc.find(f"{W}tcPr/{W}tcBorders")
            for side in side_names:
                if eff.get(side) not in LINE_VALS:
                    continue
                e = tcb.find(f"{W}{side}") if tcb is not None else None
                if not (e is not None and wattr(e, "val") in ("nil", "none")):
                    all_nil = False
        if all_nil:
            return False
    return tbl_v


def ptext(p) -> str:
    return "".join(t.text or "" for t in p.iter(f"{W}t")).strip()


def extract_style_info(doc, styles, theme=None) -> dict:
    smap = style_map(styles)
    defaults = styles.find(f"{W}docDefaults") if styles is not None else None
    lang = defaults.find(f"{W}rPrDefault/{W}rPr/{W}lang") if defaults is not None else None
    theme_map = theme_font_map(theme, wattr(lang, "eastAsia"))

    def measured_style(sid, p=None):
        return effective(smap, sid, p, defaults, theme_map)

    body = doc.find(f"{W}body")
    kids = [c for c in list(body) if c.tag == f"{W}p"] if body is not None else []
    sects = list(doc.iter(f"{W}sectPr"))
    sect = sects[-1] if sects else None
    pgSz = sect.find(f"{W}pgSz") if sect is not None else None
    pgMar = sect.find(f"{W}pgMar") if sect is not None else None
    w_tw = int(wattr(pgSz, "w") or 11906)
    h_tw = int(wattr(pgSz, "h") or 16838)
    margins = {k: int(wattr(pgMar, k) or (1800 if k in ("left", "right") else 1440))
               for k in ("top", "bottom", "left", "right")}

    def find_style_id(want_name: str, fallback: str) -> str:
        for sid, st in smap.items():
            nm = (wattr(st.find(f"{W}name"), "val") or "").lower()
            if nm == want_name:
                return sid
        return fallback

    normal_id = find_style_id("normal", "Normal")
    h_ids = {1: find_style_id("heading 1", "Heading1"), 2: find_style_id("heading 2", "Heading2")}

    def sid_of(p):
        pr = p.find(f"{W}pPr")
        st = pr.find(f"{W}pStyle") if pr is not None else None
        return wattr(st, "val") or normal_id

    def sample_style(ids: set[str], pat: str | None = None) -> dict:
        effs = []
        for p in kids:
            t = ptext(p)
            if not t or (ids and sid_of(p) not in ids):
                if ids or pat is None:
                    continue
            if pat and (len(t) > 50 or not re.match(pat, t)):
                continue
            eff = measured_style(sid_of(p), p)
            if pat and not eff.get("bold"):
                continue
            effs.append(eff)
            if len(effs) >= 5:
                break
        base = effs[0] if effs else measured_style(normal_id)
        # Majority vote across sampled heading paragraphs
        for key in ("sz_half_pt", "bold", "jc"):
            vals = [e.get(key) for e in effs if e.get(key) is not None]
            if vals:
                base[key] = max(set(vals), key=vals.count)
        fkeys = {k for e in effs for k in e.get("fonts", {})}
        base["fonts"] = dict(base.get("fonts", {}))
        for k in fkeys:
            vals = [e["fonts"][k] for e in effs if k in e.get("fonts", {})]
            if vals:
                base["fonts"][k] = max(set(vals), key=vals.count)
        return base

    normal_eff = measured_style(normal_id)
    body_effs = []
    for p in kids:
        t = ptext(p)
        if len(t) >= 25 and sid_of(p) not in (h_ids[1], h_ids[2]) and not re.match(r"^[\[\d]", t):
            body_effs.append(measured_style(sid_of(p), p))
            if len(body_effs) >= 8:
                break
    nb = dict(normal_eff)
    if body_effs:
        for key in ("sz_half_pt", "jc"):
            vals = [e.get(key) for e in body_effs if e.get(key) is not None]
            if vals:
                nb[key] = max(set(vals), key=vals.count)
        merged_ind = dict(nb.get("ind", {}))
        for k in ("firstLine", "firstLineChars"):
            vals = [int(e.get("ind", {}).get(k, 0) or 0) for e in body_effs]
            merged_ind[k] = max(set(vals), key=vals.count)
        nb["ind"] = merged_ind
        for k in ("ascii", "eastAsia"):
            vals = [e["fonts"][k] for e in body_effs if k in e.get("fonts", {})]
            if vals:
                nb["fonts"] = {**nb.get("fonts", {}), k: max(set(vals), key=vals.count)}

    h1_eff = sample_style({h_ids[1]}, None) if any(sid_of(p) == h_ids[1] and ptext(p) for p in kids) else sample_style(set(), r"^[一二三四五六七八九十]+、")
    h2_eff = sample_style({h_ids[2]}, None) if any(sid_of(p) == h_ids[2] and ptext(p) for p in kids) else sample_style(set(), r"^（[一二三四五六七八九十]+）")

    def font_brief(e: dict) -> dict:
        f, sp, ind = e.get("fonts", {}), e.get("spacing", {}), e.get("ind", {})
        return {
            "ascii_font": f.get("ascii", "Times New Roman"),
            "east_asia_font": f.get("eastAsia", "宋体"),
            "size_pt": (e.get("sz_half_pt") or 24) / 2.0,
            "bold": bool(e.get("bold", False)),
            "align": e.get("jc") or "left",
            "line_twips": sp.get("line", 240),
            "line_rule": sp.get("lineRule", "auto"),
            "before_twips": sp.get("before", 0),
            "after_twips": sp.get("after", 0),
            "first_line_twips": ind.get("firstLine", 0),
            "first_line_chars": ind.get("firstLineChars", 0),
        }

    twips_to_cm = lambda x: round(x / 567.0, 2)
    emu_to_cm = lambda x: round(x / 360000.0, 2)

    tbls = list(doc.iter(f"{W}tbl"))
    v_counts = sum(1 for t in tbls if table_verticals(t, smap))
    if not tbls:
        tstyle = "none"
    elif v_counts == 0:
        tstyle = "three_line"
    elif v_counts == len(tbls):
        tstyle = "grid"
    else:
        tstyle = "mixed"

    cxs = [int(e.get("cx")) for e in doc.iter(f"{WP}extent") if e.get("cx") and e.get("cx").isdigit()]
    cx = sorted(cxs)[len(cxs) // 2] if cxs else None
    highlight = any((h.get(W + "val") or "none").lower() != "none" for h in doc.iter(f"{W}highlight"))

    return {
        "page": {
            "width_twips": w_tw, "height_twips": h_tw,
            "width_cm": twips_to_cm(w_tw), "height_cm": twips_to_cm(h_tw),
            "margins_twips": margins,
            "margins_cm": {k: twips_to_cm(v) for k, v in margins.items()},
        },
        "normal": font_brief(nb),
        "heading1": font_brief(h1_eff),
        "heading2": font_brief(h2_eff),
        "table_style_majority": tstyle,
        "figure_width_emu": cx,
        "figure_width_cm": emu_to_cm(cx) if cx else None,
        "highlight_present": highlight,
        "superscript_citations_present": any(
            (r.find(f"{W}rPr/{W}vertAlign") is not None
             and wattr(r.find(f"{W}rPr/{W}vertAlign"), "val") == "superscript"
             and re.match(r"^\s*\[\d", "".join(t.text or "" for t in r.iter(f"{W}t"))))
            for r in doc.iter(f"{W}r")
        ),
        "footer_reference_present": any(s.find(f"{W}footerReference") is not None for s in sects),
    }


def cmd_measure(args) -> int:
    with zipfile.ZipFile(args.docx) as z:
        doc = ET.fromstring(z.read("word/document.xml"))
        styles = ET.fromstring(z.read("word/styles.xml")) if "word/styles.xml" in z.namelist() else None
        theme = ET.fromstring(z.read("word/theme/theme1.xml")) if "word/theme/theme1.xml" in z.namelist() else None
    info = extract_style_info(doc, styles, theme)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"PROFILE_JSON: {Path(args.out).resolve()}")
    p = info["page"]
    n, h1, h2 = info["normal"], info["heading1"], info["heading2"]
    m = p["margins_twips"]
    m_str = f"{m['top']}:{m['bottom']}:{m['left']}:{m['right']}"
    print(f"PAGE_TWIPS: {p['width_twips']}x{p['height_twips']}")
    print(f"MARGINS_TWIPS(top:bottom:left:right): {m_str}")
    print(f"NORMAL: {n['east_asia_font']}/{n['ascii_font']} size_pt={n['size_pt']} "
          f"first_line_twips={n['first_line_twips']} first_line_chars={n['first_line_chars']} "
          f"line_twips={n['line_twips']} line_rule={n['line_rule']}")
    print(f"HEADING1: {h1['east_asia_font']}/{h1['ascii_font']} size_pt={h1['size_pt']} bold={h1['bold']}")
    print(f"HEADING2: {h2['east_asia_font']}/{h2['ascii_font']} size_pt={h2['size_pt']} bold={h2['bold']}")
    print(f"TABLE_STYLE: {info['table_style_majority']}")
    print(f"FIGURE_WIDTH_EMU: {info['figure_width_emu']}")
    print(f"HIGHLIGHT: {info['highlight_present']}")
    print(f"SUPERSCRIPT_CITATIONS: {info['superscript_citations_present']}")
    print(f"FOOTER_REF: {info['footer_reference_present']}")
    return 0


# ---------------------------------------------------------------------------
# check (read-only, stdlib)
# ---------------------------------------------------------------------------

def image_size(data: bytes):
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":
        i = 2
        sof = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
               0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
        while i + 1 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            while i < len(data) and data[i] == 0xFF:
                i += 1
            if i >= len(data):
                break
            marker = data[i]
            i += 1
            if marker == 0xDA:
                break
            if marker == 0x01 or 0xD0 <= marker <= 0xD9:
                continue
            if i + 2 > len(data):
                break
            length = int.from_bytes(data[i:i + 2], "big")
            if length < 2 or i + length > len(data):
                break
            if marker in sof and length >= 7:
                height, width = struct.unpack(">HH", data[i + 3:i + 7])
                return width, height
            i += length
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    if data[:2] == b"BM" and len(data) >= 26:
        width, height = struct.unpack("<ii", data[18:26])
        return abs(width), abs(height)
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:
        return None


def cmd_check(args) -> int:
    errors: list[str] = []
    notes: list[str] = []
    try:
        with zipfile.ZipFile(args.docx) as z:
            names = set(z.namelist())
            doc = ET.fromstring(z.read("word/document.xml"))
            rels_root = ET.fromstring(z.read("word/_rels/document.xml.rels"))
            rels = {r.get("Id"): (r.get("Target", ""), r.get("TargetMode")) for r in list(rels_root)}
            referenced = set()
            for n in names:
                if n.endswith(".rels"):
                    rr = ET.fromstring(z.read(n))
                    base_dir = posixpath.dirname(posixpath.dirname(n))
                    for r in list(rr):
                        if r.get("TargetMode") != "External":
                            t = r.get("Target", "")
                            referenced.add(t.lstrip("/") if t.startswith("/") else posixpath.normpath(posixpath.join(base_dir, t)))

            all_p = list(doc.iter(f"{W}p"))
            full_text = "\n".join(ptext(p) for p in all_p)
            if not full_text and not list(doc.iter(f"{W}drawing")):
                errors.append("Document body is empty")

            for i, d in enumerate(doc.iter(f"{W}drawing"), 1):
                blip = d.find(f".//{A}blip")
                if blip is None:
                    continue
                rid = blip.get(f"{R}embed")
                if not rid or rid not in rels:
                    errors.append(f"Drawing {i}: broken r:embed {rid!r}")
                    continue
                tgt, mode = rels[rid]
                if mode == "External":
                    notes.append(f"Drawing {i}: externally linked image (not embedded): {tgt}")
                    continue
                part = tgt.lstrip("/") if tgt.startswith("/") else posixpath.normpath(posixpath.join("word", tgt))
                if part not in names:
                    errors.append(f"Drawing {i}: missing image part {part}")
                    continue
                extents = [("wp:extent", e) for e in d.findall(f".//{WP}extent")]
                extents += [("a:xfrm/a:ext", e) for e in d.findall(f".//{A}xfrm/{A}ext")]
                sz = image_size(z.read(part)) if extents else None
                if sz and sz[0] > 0 and sz[1] > 0:
                    for label, ext in extents:
                        if not ext.get("cx") or not ext.get("cy"):
                            continue
                        cx, cy = int(ext.get("cx")), int(ext.get("cy"))
                        if cx <= 0 or cy <= 0:
                            continue
                        exp_cy = round(sz[1] / sz[0] * cx)
                        if exp_cy > 0 and abs(cy - exp_cy) / exp_cy > 0.015:
                            errors.append(f"Image aspect ratio mismatch {part} ({label}): "
                                          f"cy={cy}, expected≈{exp_cy}")
                elif extents:
                    notes.append(f"Drawing {i}: pixel dimensions unavailable for {part}; aspect ratio not checked")

            orphans = [n for n in names if n.startswith("word/media/") and n not in referenced]
            if orphans:
                notes.append(f"Unreferenced media parts: {len(orphans)}")

            # Numbering and cross-reference checks
            body = doc.find(f"{W}body")
            kids = list(body) if body is not None else []
            cap_re = re.compile(r"^(?:图|Figure)\s*(\d+)(?=[\s　:：.—–-]|$)")
            caps = []
            cap_body_idx = set()
            for i, el in enumerate(kids):
                if el.tag != f"{W}p":
                    continue
                t = ptext(el)
                m = cap_re.match(t)
                if m and len(t) <= 90:
                    has_img_near = any(
                        kids[j].tag == f"{W}p" and kids[j].find(f".//{A}blip") is not None
                        for j in range(max(0, i - 3), i)
                    )
                    if has_img_near:
                        caps.append(int(m.group(1)))
                        cap_body_idx.add(i)
            if caps:
                if len(set(caps)) != len(caps) or sorted(set(caps)) != list(range(1, max(caps) + 1)):
                    errors.append(f"Figure numbers are not contiguous from 1: {sorted(caps)}")
                prose = "\n".join(
                    ptext(kids[i]) for i, el in enumerate(kids)
                    if el.tag == f"{W}p" and i not in cap_body_idx and el.find(f".//{A}blip") is None
                )
                refs = sorted(set(int(x) for x in re.findall(r"(?:图|Figure)\s*(\d+)", prose)))
                missing_refs = sorted(set(refs) - set(caps))
                if missing_refs:
                    errors.append(f"Referenced figure numbers without captions: {missing_refs}")

            # Table numbering for captions directly preceding tables
            tcap_re = re.compile(r"^(?:表|Table)\s*(\d+)(?=[\s　:：.—–-]|$)")
            tnums = []
            for i, el in enumerate(kids):
                if el.tag != f"{W}p":
                    continue
                t = ptext(el)
                m = tcap_re.match(t)
                if m and len(t) <= 90:
                    after = [c for c in kids[i + 1:i + 4] if c.tag != f"{W}p" or ptext(c)]
                    if after and after[0].tag == f"{W}tbl":
                        tnums.append(int(m.group(1)))
            if tnums and (len(set(tnums)) != len(tnums) or sorted(set(tnums)) != list(range(1, max(tnums) + 1))):
                errors.append(f"Table caption numbers are not contiguous from 1: {sorted(tnums)}")

            # Markdown syntax patterns in paragraph text
            n_hash = sum(1 for p in all_p if re.match(r"^#{1,6}\s+\S", ptext(p)))
            n_img = sum(1 for p in all_p if re.search(r"!\[[^\]]*\]\([^)]+\)", ptext(p)))
            n_hl = sum(1 for p in all_p if re.search(r"==[^=\n]+==", ptext(p)))
            n_bold = sum(1 for p in all_p if re.search(r"(?<!\*)\*\*(?!\*)[^*\n]*[\w\u4e00-\u9fff][^*\n]*(?<!\*)\*\*(?!\*)", ptext(p)))
            if n_hash or n_img or n_hl or n_bold:
                errors.append(f"Markdown syntax patterns present (headings={n_hash}, images={n_img}, highlight={n_hl}, bold={n_bold})")

            if args.expect_table_style:
                smap = style_map(ET.fromstring(z.read("word/styles.xml")) if "word/styles.xml" in names else None)
                tbls = list(doc.iter(f"{W}tbl"))
                bad = [i for i, t in enumerate(tbls, 1)
                       if (args.expect_table_style == "three_line" and table_verticals(t, smap))
                       or (args.expect_table_style == "grid" and not table_verticals(t, smap))]
                if bad:
                    errors.append(f"Table border layout differs from --expect-table-style {args.expect_table_style}: indices {bad}")

            for req in args.require_text or []:
                if req not in full_text:
                    errors.append(f"Missing required text: {req!r}")
    except Exception as e:
        errors.append(f"Cannot read docx: {e}")

    for e in errors:
        print(f"ERROR: {e}")
    for n in notes:
        print(f"NOTE: {n}")
    print(f"CHECK: {'PASS' if not errors else 'FAIL'}")
    return 0 if not errors else 1


# ---------------------------------------------------------------------------
# clean (lxml, preserves namespaces & mc:Ignorable)
# ---------------------------------------------------------------------------

def cmd_clean(args) -> int:
    try:
        from lxml import etree
    except ImportError:
        print("ERROR: lxml is required for clean (pip install lxml)", file=sys.stderr)
        return 2

    inp = Path(args.docx).resolve()
    out = inp if args.in_place else Path(args.out).resolve()
    with zipfile.ZipFile(inp) as z:
        infos = z.infolist()
        parts = {i.filename: z.read(i.filename) for i in infos}

    def ordered_child(parent, name: str, order):
        qname = W + name
        el = parent.find(qname)
        if el is None:
            el = etree.Element(qname)
        else:
            parent.remove(el)
        successors = {W + n for n in order[order.index(name) + 1:]}
        for i, existing in enumerate(parent):
            if existing.tag in successors:
                parent.insert(i, el)
                break
        else:
            parent.append(el)
        return el

    removed_fonts = 0
    target_xmls = [n for n in parts if n == "word/document.xml" or n == "word/styles.xml"
                   or re.fullmatch(r"word/(header|footer)\d+\.xml", n)]
    for name in target_xmls:
        root = etree.fromstring(parts[name])
        for rf in root.iter(f"{W}rFonts"):
            for k in list(rf.attrib):
                if k.split("}")[-1] in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
                    del rf.attrib[k]
                    removed_fonts += 1
        parts[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    if not args.keep_heading_color and "word/styles.xml" in parts:
        sroot = etree.fromstring(parts["word/styles.xml"])
        h_names = {f"heading {lv}" for lv in range(1, 5)}
        h_sids = {f"Heading{lv}" for lv in range(1, 5)}
        for st in sroot.findall(f"{W}style"):
            nm = (wattr(st.find(f"{W}name"), "val") or "").lower()
            sid = st.get(W + "styleId", "")
            if nm in h_names or sid in h_sids:
                rPr = ordered_child(st, "rPr", STYLE_ORDER)
                c = ordered_child(rPr, "color", RPR_ORDER)
                c.attrib.clear()
                c.set(f"{W}val", "000000")
        parts["word/styles.xml"] = etree.tostring(sroot, xml_declaration=True, encoding="UTF-8", standalone=True)

    if args.tables:
        droot = etree.fromstring(parts["word/document.xml"])
        selected_idx = None
        if args.table_indices:
            selected_idx = {int(x) for x in re.split(r"[,\s]+", args.table_indices.strip()) if x}
        for t_index, tbl in enumerate(droot.iter(f"{W}tbl"), 1):
            if selected_idx is not None and t_index not in selected_idx:
                continue
            tblPr = tbl.find(f"{W}tblPr")
            if tblPr is None:
                tblPr = etree.Element(f"{W}tblPr")
                tbl.insert(0, tblPr)
            lay = ordered_child(tblPr, "tblLayout", TBLPR_ORDER)
            lay.set(f"{W}type", "fixed")
            tb = ordered_child(tblPr, "tblBorders", TBLPR_ORDER)
            for side in ("top", "bottom", "left", "right", "start", "end", "insideH", "insideV"):
                e = ordered_child(tb, side, TBL_BORDERS_ORDER)
                e.attrib.clear()
                e.set(f"{W}val", "nil")

            def set_b(tc, side, sz):
                tcPr = tc.find(f"{W}tcPr")
                if tcPr is None:
                    tcPr = etree.Element(f"{W}tcPr")
                    tc.insert(0, tcPr)
                tcb = ordered_child(tcPr, "tcBorders", TCPR_ORDER)
                e = ordered_child(tcb, side, TC_BORDERS_ORDER)
                e.attrib.clear()
                if sz is None:
                    e.set(f"{W}val", "nil")
                else:
                    e.set(f"{W}val", "single")
                    e.set(f"{W}sz", str(sz))
                    e.set(f"{W}space", "0")
                    e.set(f"{W}color", "000000")

            rows = tbl.findall(f"{W}tr")
            nrows = len(rows)
            for ri, tr in enumerate(rows):
                trPr = tr.find(f"{W}trPr")
                if trPr is None:
                    trPr = etree.Element(f"{W}trPr")
                    tr.insert(0, trPr)
                cs = ordered_child(trPr, "cantSplit", TRPR_ORDER)
                if not onoff(cs):
                    cs.attrib.pop(f"{W}val", None)
                if ri == 0:
                    th = ordered_child(trPr, "tblHeader", TRPR_ORDER)
                    if not onoff(th):
                        th.attrib.pop(f"{W}val", None)
                for tc in tr.findall(f"{W}tc"):
                    if args.tables == "three_line":
                        top = 12 if ri == 0 else None
                        bot = None
                        if ri == nrows - 1:
                            bot = 12
                        elif ri == 0:
                            bot = 6
                        set_b(tc, "top", top)
                        set_b(tc, "bottom", bot)
                        set_b(tc, "left", None)
                        set_b(tc, "right", None)
                        set_b(tc, "start", None)
                        set_b(tc, "end", None)
                    else:
                        for side in ("top", "bottom", "left", "right", "start", "end"):
                            set_b(tc, side, 4)
                    for p in tc.findall(f"{W}p"):
                        pPr = p.find(f"{W}pPr")
                        if pPr is None:
                            pPr = etree.Element(f"{W}pPr")
                            p.insert(0, pPr)
                        kn = ordered_child(pPr, "keepNext", PPR_ORDER)
                        if ri == 0:
                            if not onoff(kn):
                                kn.attrib.pop(f"{W}val", None)
                        else:
                            kn.set(f"{W}val", "0")
                        ind = ordered_child(pPr, "ind", PPR_ORDER)
                        ind.set(f"{W}firstLine", "0")
                        ind.set(f"{W}firstLineChars", "0")
                        ind.attrib.pop(f"{W}hanging", None)
                        ind.attrib.pop(f"{W}hangingChars", None)
        parts["word/document.xml"] = etree.tostring(droot, xml_declaration=True, encoding="UTF-8", standalone=True)

    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{out.stem}_clean_", suffix=".docx", dir=str(out.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            written = set()
            for info in infos:
                if info.filename in parts and info.filename not in written:
                    z.writestr(info, parts[info.filename])
                    written.add(info.filename)
            for name, data in parts.items():
                if name not in written:
                    z.writestr(name, data)
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"CLEAN: {out}")
    print(f"REMOVED_FONT_ATTRS: {removed_fonts}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Measure reference styles, normalize document XML, or verify document integrity",
                                 epilog="Exit codes: 0=success, 1=check failure, 2=argument, dependency or input error")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ep = ap.epilog

    m = sub.add_parser("measure", help="Measure formatting parameters from a reference docx (standard library)", epilog=ep)
    m.add_argument("docx", help="Input .docx path")
    m.add_argument("-o", "--out", help="Write style parameter JSON to path")
    m.set_defaults(func=cmd_measure)

    c = sub.add_parser("check", help="Check document package, images, numbering and text patterns (standard library)", epilog=ep)
    c.add_argument("docx", help="Input .docx path")
    c.add_argument("--expect-table-style", choices=["three_line", "grid"], help="Verify table border layout against this style")
    c.add_argument("--require-text", action="append", help="Verify this text occurs in the document (repeatable)")
    c.set_defaults(func=cmd_check)

    cl = sub.add_parser("clean", help="Normalize theme font attributes and Heading style colors (requires lxml)", epilog=ep)
    cl.add_argument("docx", help="Input .docx path")
    cl.add_argument("-o", "--out", help="Output .docx path")
    cl.add_argument("--in-place", action="store_true", help="Write result back to the input .docx")
    cl.add_argument("--keep-heading-color", action="store_true", help="Keep existing Heading style colors")
    cl.add_argument("--tables", choices=["three_line", "grid"], help="Set table border layout to this style")
    cl.add_argument("--table-indices", help="Comma-separated 1-based table indices to restyle, e.g. '1,3' (used with --tables)")
    cl.set_defaults(func=cmd_clean)

    args = ap.parse_args()
    if args.cmd == "clean" and not (args.out or args.in_place):
        ap.error("clean requires -o or --in-place")
    if args.cmd == "clean" and args.table_indices and not args.tables:
        ap.error("--table-indices requires --tables")
    if args.cmd == "clean" and args.table_indices:
        try:
            vals = [int(x) for x in re.split(r"[,\s]+", args.table_indices.strip()) if x]
            if not vals or any(v < 1 for v in vals):
                raise ValueError
        except ValueError:
            ap.error("--table-indices expects positive 1-based integers")
    try:
        return args.func(args)
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
