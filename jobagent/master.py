"""Your master resume file: the one attached when a job has no tailored resume.

Upload it once in Settings (PDF or Word). Until you do, a Word file is built
from the master resume text in Settings, so applications never go without one.
"""
from __future__ import annotations

import os
import re

from .config import DATA, full_name, load_profile

DIR = os.path.join(DATA, "master-resume")
TYPES = {".pdf": "application/pdf",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def uploaded() -> str | None:
    if not os.path.isdir(DIR):
        return None
    files = [os.path.join(DIR, f) for f in os.listdir(DIR)
             if os.path.splitext(f)[1].lower() in TYPES and not f.startswith("_generated")]
    return max(files, key=os.path.getmtime) if files else None


def save(name: str, data: bytes) -> str:
    ext = os.path.splitext(name)[1].lower()
    if ext not in TYPES:
        raise ValueError("Upload a PDF or Word (.docx) file.")
    if not data or len(data) > 10 * 1024 * 1024:
        raise ValueError("The file is empty or larger than 10 MB.")
    os.makedirs(DIR, exist_ok=True)
    for f in os.listdir(DIR):
        os.remove(os.path.join(DIR, f))
    safe = re.sub(r"[^\w.\- ]+", "_", os.path.basename(name)).strip() or f"resume{ext}"
    path = os.path.join(DIR, safe)
    with open(path, "wb") as f:
        f.write(data)
    return path


def path() -> str | None:
    """The uploaded file, or a Word file built from the master resume text."""
    up = uploaded()
    if up:
        return up
    p = load_profile()
    text = (p.get("resume_text") or "").strip()
    if not text:
        return None
    from .resume_docx import markdown_to_docx
    os.makedirs(DIR, exist_ok=True)
    name = re.sub(r"\W+", "_", full_name(p)).strip("_") or "My"
    out = os.path.join(DIR, f"_generated_{name}_Resume.docx")
    if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(os.path.join(DATA, "profile.json")):
        markdown_to_docx(text, out)
    return out


def display_name(p: str) -> str:
    return os.path.basename(p).removeprefix("_generated_")
