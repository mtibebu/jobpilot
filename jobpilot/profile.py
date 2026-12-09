"""Resume -> structured profile. The profile is the single source of truth for tailoring and fact-checking."""
from __future__ import annotations

from pathlib import Path

import yaml

from . import llm
from .models import Profile

SYSTEM = """You convert a resume into a structured candidate profile.
Copy facts exactly as written. Do not infer, embellish, round up numbers, or add skills that are not on the page.
If a field isn't present, leave it empty. Keep every experience bullet, verbatim or near-verbatim.
If several resume variants are given, merge them: keep every distinct fact and bullet from any variant,
and don't duplicate bullets that state the same fact.
Skills: list concrete technologies, platforms, methods and domains that the resume actually names."""


def read_resume_text(path: Path) -> str:
    suf = path.suffix.lower()
    if suf == ".pdf":
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)
    if suf == ".docx":
        import docx
        d = docx.Document(str(path))
        return "\n".join(p.text for p in d.paragraphs)
    return path.read_text()


def import_resume(resume: Path | list[Path], out: Path, model: str) -> Profile:
    """Accepts one resume or several variants; facts from all of them are merged into one profile."""
    paths = resume if isinstance(resume, list) else [resume]
    text = "\n\n".join(f"<variant file='{p.name}'>\n{read_resume_text(p)}\n</variant>" for p in paths)
    if len(text.strip()) < 200:
        raise ValueError("Couldn't extract text from the resume (scanned PDF?). Export a text PDF or .docx.")
    prof = llm.structured(model, SYSTEM, f"<resume>\n{text}\n</resume>", Profile, max_tokens=8000)
    save_profile(prof, out)
    return prof


def save_profile(p: Profile, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    header = ("# Generated from your resume. Review it: this file is what tailoring may draw on,\n"
              "# and anything not here will be flagged as unsupported. Fill in work_authorization,\n"
              "# needs_sponsorship and standard_answers yourself.\n")
    out.write_text(header + yaml.safe_dump(p.model_dump(), sort_keys=False, allow_unicode=True, width=110))


def load_profile(path: Path) -> Profile:
    return Profile.model_validate(yaml.safe_load(path.read_text()))
