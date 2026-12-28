"""Render a tailored resume (simple Markdown) into an ATS-friendly .docx.

Supported Markdown, which is all the tailoring step is asked to produce:
  # Name                 -> large name line
  plain line under name  -> contact line(s)
  ## SECTION             -> section heading with a rule
  ### Role | Company | Dates -> bold sub-heading
  - bullet               -> bullet point
  **bold** inline        -> bold run
Single column, no tables, text boxes or images, standard fonts: the layout ATS
parsers read most reliably.
"""
from __future__ import annotations

import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

_BOLD = re.compile(r"\*\*(.+?)\*\*")


def _runs(paragraph, text: str, size: float = 10.5, bold: bool = False) -> None:
    pos = 0
    for m in _BOLD.finditer(text):
        if m.start() > pos:
            r = paragraph.add_run(text[pos:m.start()])
            r.bold, r.font.size = bold, Pt(size)
        r = paragraph.add_run(m.group(1))
        r.bold, r.font.size = True, Pt(size)
        pos = m.end()
    if pos < len(text):
        r = paragraph.add_run(text[pos:])
        r.bold, r.font.size = bold, Pt(size)


def _rule(paragraph) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    border = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for k, v in (("val", "single"), ("sz", "6"), ("space", "1"), ("color", "444444")):
        bottom.set(qn(f"w:{k}"), v)
    border.append(bottom)
    p_pr.append(border)


def _spacing(paragraph, before: float = 0, after: float = 2) -> None:
    fmt = paragraph.paragraph_format
    fmt.space_before, fmt.space_after = Pt(before), Pt(after)


def markdown_to_docx(markdown: str, path: str, *, header: bool = True) -> str:
    """header=False for letters: no centered contact block at the top."""
    doc = Document()
    for section in doc.sections:
        section.left_margin = section.right_margin = Pt(46)
        section.top_margin = section.bottom_margin = Pt(40)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)

    in_header = header
    for raw in markdown.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("# "):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _runs(p, line[2:].strip(), size=18, bold=True)
            _spacing(p, after=0)
            continue
        if line.startswith("## "):
            in_header = False
            p = doc.add_paragraph()
            _runs(p, line[3:].strip().upper(), size=11.5, bold=True)
            _spacing(p, before=8, after=3)
            _rule(p)
            continue
        if line.startswith("### "):
            in_header = False
            p = doc.add_paragraph()
            _runs(p, line[4:].strip(), size=10.5, bold=True)
            _spacing(p, before=4, after=1)
            continue
        stripped = line.lstrip()
        if stripped.startswith(("- ", "* ", "• ")):
            p = doc.add_paragraph(style="List Bullet")
            _runs(p, stripped[2:].strip())
            _spacing(p, after=1)
            continue
        p = doc.add_paragraph()
        if in_header:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _runs(p, line.strip())
        _spacing(p, after=2)
    doc.save(path)
    return path
