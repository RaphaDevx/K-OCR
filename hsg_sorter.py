#!/usr/bin/env python3
"""
hsg_sorter.py — KI-Sortierung + Anreicherung für K-OCR Output
Nimmt fertige MD-Dateien aus K-OCR/output/{kurs}/ und:
  1. Kopiert Original nach FS26/{Fach}/02_Originals/  (falls noch nicht da)
  2. Klassifiziert via Claude Haiku → Kategorie (Vorlesungsfolien/Literatur/Aufgaben/Notizen/Audio)
  3. Fügt Executive Summary + BibTeX-Zitation als Frontmatter ein
  4. Legt Working Copy in FS26/{Fach}/{Kategorie}/ ab
  5. Aktualisiert notebooklm_sources.md im Fachordner

Usage:
  python hsg_sorter.py --course tourismus
  python hsg_sorter.py --course tourismus --no-ai   # heuristisch, kein API-Key nötig
"""

import argparse
import json
import logging
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

# .env laden
_env = Path(__file__).parent / ".env"
if _env.exists():
    for _l in _env.read_text().splitlines():
        _l = _l.strip()
        if _l and not _l.startswith("#") and "=" in _l:
            k, v = _l.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")

CATEGORY_DIRS = {
    "Vorlesungsfolien": "03_Vorlesungsfolien",
    "Literatur":        "04_Literatur",
    "Aufgaben":         "05_Aufgaben",
    "Notizen":          "06_Notizen",
    "Audio":            "07_Audio",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [HSG-Sorter] %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(Path(__file__).parent / "hsg_sorter.log", mode="a"),
    ],
)
log = logging.getLogger(__name__)


# ── KI-Anreicherung ────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """Du bist ein akademischer Dokumenten-Assistent für HSG-Studierende.
Analysiere den Dokumententext und antworte NUR mit gültigem JSON (kein Markdown-Block).

Schema:
{
  "category": "<Vorlesungsfolien|Literatur|Aufgaben|Notizen|Audio>",
  "title": "<Dokumenttitel>",
  "authors": ["<Autor1>"],
  "year": <Zahl oder null>,
  "source_type": "<article|book|inproceedings|misc>",
  "executive_summary": "<2-3 präzise deutsche Sätze für KI-Vorauswahl>",
  "citation_key": "<autorJAHRstichwort z.B. gehl2011life>",
  "journal_or_publisher": "<Zeitschrift/Verlag oder null>"
}

Kategorien:
- Vorlesungsfolien: Präsentationen, Slides, Unterlagen
- Literatur: wissenschaftliche Artikel, Bücher, Berichte
- Aufgaben: Übungen, Hausaufgaben, Fragebögen, Aufträge
- Notizen: persönliche Mitschriften, Reflexionen
- Audio: transkribierte Audioaufnahmen
"""


def ai_classify(text: str, filename: str, subject: str) -> dict:
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        snippet = text[:6000]
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=700,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": f"Datei: {filename}\nFach: {subject}\n\n{snippet}"}],
        )
        raw = resp.content[0].text.strip()
        raw = re.sub(r"^```json\s*|```\s*$", "", raw, flags=re.MULTILINE).strip()
        return json.loads(raw)
    except Exception as e:
        log.warning("KI-Klassifizierung fehlgeschlagen (%s): %s", filename, e)
        return None


def heuristic_classify(filename: str, text: str) -> dict:
    name = filename.lower()
    if any(k in name for k in ("aufgabe", "assignment", "fragebogen", "übung", "auftrag")):
        cat = "Aufgaben"
    elif any(k in name for k in ("vorlesung", "slides", "folien", "präsentation")):
        cat = "Vorlesungsfolien"
    elif filename.lower().endswith((".m4a", ".mp3", ".wav")):
        cat = "Audio"
    elif any(k in name for k in ("theorie", "studie", "paper", "artikel", "journal")):
        cat = "Literatur"
    elif name.endswith(".pptx") or name.endswith(".ppt"):
        cat = "Vorlesungsfolien"
    else:
        cat = "Notizen"
    stem = re.sub(r"[^a-z0-9]", "", Path(filename).stem.lower())[:20]
    return {
        "category": cat,
        "title": Path(filename).stem,
        "authors": [],
        "year": None,
        "source_type": "misc",
        "executive_summary": f"Dokument '{Path(filename).stem}' — heuristische Klassifizierung.",
        "citation_key": stem or "unknown",
        "journal_or_publisher": None,
    }


def build_citation(data: dict) -> str:
    t    = data.get("source_type", "misc")
    key  = data.get("citation_key", "unknown")
    titl = data.get("title", "?")
    auth = " and ".join(data.get("authors") or []) or "Unbekannt"
    yr   = data.get("year") or ""
    pub  = data.get("journal_or_publisher") or "HSG FS26"

    fields = f"  author  = {{{auth}}},\n  title   = {{{titl}}},\n  year    = {{{yr}}},"
    if t == "article":
        return f"@article{{{key},\n{fields}\n  journal = {{{pub}}},\n}}"
    elif t == "book":
        return f"@book{{{key},\n{fields}\n  publisher = {{{pub}}},\n}}"
    else:
        return f"@misc{{{key},\n{fields}\n  note    = {{{pub}}},\n}}"


def build_enriched_md(data: dict, original_text: str, filename: str, subject: str) -> str:
    authors = ", ".join(data.get("authors") or []) or "Unbekannt"
    year    = data.get("year") or "o.J."
    title   = data.get("title", Path(filename).stem)
    cat     = data.get("category", "Notizen")
    summary = data.get("executive_summary", "—")
    cit     = build_citation(data)
    key     = data.get("citation_key", "unknown")

    return (
        f"---\n"
        f'title: "{title}"\n'
        f'authors: "{authors}"\n'
        f"year: {year}\n"
        f'subject: "{subject}"\n'
        f'category: "{cat}"\n'
        f'citation_key: "{key}"\n'
        f'source_file: "{filename}"\n'
        f"---\n\n"
        f"## Executive Summary\n\n{summary}\n\n"
        f"---\n\n"
        f"## Zotero-Zitation (BibTeX / LaTeX)\n\n"
        f"```bibtex\n{cit}\n```\n\n"
        f"---\n\n"
        f"## Inhalt\n\n{original_text}\n"
    )


def update_notebooklm_index(subject_dir: Path, orig_name: str, cat: str, data: dict, md_dest: Path):
    idx = subject_dir / "notebooklm_sources.md"
    ts  = datetime.now().strftime("%Y-%m-%d %H:%M")
    rel = md_dest.relative_to(subject_dir)
    entry = (
        f"\n## {data.get('title', orig_name)}\n"
        f"- **Datei:** `{orig_name}` → [`{rel}`]({rel})\n"
        f"- **Kategorie:** {cat}\n"
        f"- **Autoren:** {', '.join(data.get('authors') or []) or '—'} ({data.get('year') or 'o.J.'})\n"
        f"- **Zitation:** `{data.get('citation_key', '—')}`\n"
        f"- **Verarbeitet:** {ts}\n"
        f"- **Executive Summary:** {data.get('executive_summary', '—')}\n"
    )
    if not idx.exists():
        idx.write_text(
            f"# NotebookLM Quellen-Index — {subject_dir.name}\n\n"
            f"Alle Quellen aus der K-OCR Pipeline. "
            f"Für NotebookLM: MD-Dateien aus Kategorienordnern hochladen.\n"
            + entry,
            encoding="utf-8",
        )
    else:
        # Bereits vorhanden? Überspringen.
        existing = idx.read_text(encoding="utf-8")
        if f"`{orig_name}`" in existing:
            return
        with open(idx, "a", encoding="utf-8") as f:
            f.write(entry)


# ── Hauptfunktion ──────────────────────────────────────────────────────────────
def sort_course(course_cfg: dict, use_ai: bool = True):
    subject_name = course_cfg["course_name"]
    ocr_out_dir  = Path(course_cfg["ocr_output"])
    inbox_dir    = Path(course_cfg["local_inbox"])

    # FS26 Fachordner = Elternordner der Inbox
    subject_dir  = inbox_dir.parent
    log.info("Starte Sortierung: %s", subject_name)
    log.info("  OCR-Output: %s", ocr_out_dir)
    log.info("  Fachordner: %s", subject_dir)

    if not ocr_out_dir.exists():
        log.error("OCR-Ausgabe nicht gefunden: %s", ocr_out_dir)
        return

    # Alle MD-Dateien im OCR-Output sammeln (auch Unterordner)
    md_files = [f for f in ocr_out_dir.rglob("*.md")
                if not f.name.startswith(".") and f.name != "notebooklm_sources.md"]

    if not md_files:
        log.info("Keine MD-Dateien zum Sortieren gefunden.")
        return

    log.info("%d MD-Dateien gefunden", len(md_files))

    # Zielordner sicherstellen
    for d in CATEGORY_DIRS.values():
        (subject_dir / d).mkdir(parents=True, exist_ok=True)
    (subject_dir / "02_Originals").mkdir(parents=True, exist_ok=True)

    # Bereits sortierte Dateien nicht nochmal verarbeiten (über Index + Stem-Dedup)
    already_done = set()
    seen_stems   = set()
    idx_file = subject_dir / "notebooklm_sources.md"
    if idx_file.exists():
        idx_text = idx_file.read_text(encoding="utf-8")
        for line in idx_text.splitlines():
            m = re.search(r"`([^`]+\.md)`", line)
            if m:
                already_done.add(m.group(1))

    for md_path in sorted(md_files):
        orig_name = md_path.name
        # Deduplizierung: gleicher Dateiname aus verschiedenen Unterordnern
        if md_path.stem in seen_stems:
            log.info("Duplikat übersprungen: %s", orig_name)
            continue
        seen_stems.add(md_path.stem)

        if orig_name in already_done:
            log.info("Übersprungen (bereits sortiert): %s", orig_name)
            continue

        text = md_path.read_text(encoding="utf-8", errors="replace")

        # KI oder Heuristik
        if use_ai and ANTHROPIC_API_KEY:
            data = ai_classify(text, orig_name, subject_name)
            if not data:
                data = heuristic_classify(orig_name, text)
        else:
            data = heuristic_classify(orig_name, text)

        cat        = data.get("category", "Notizen")
        target_dir = CATEGORY_DIRS.get(cat, "06_Notizen")

        # Working Copy mit Frontmatter erstellen
        enriched = build_enriched_md(data, text, orig_name, subject_name)

        dest_dir = subject_dir / target_dir
        md_dest  = dest_dir / md_path.name
        if md_dest.exists():
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            md_dest = dest_dir / f"{md_path.stem}_{ts}.md"

        md_dest.write_text(enriched, encoding="utf-8")
        log.info("✓ %s → %s/%s", orig_name, target_dir, md_dest.name)

        # Original sichern (wenn Quelldatei in Inbox vorhanden)
        orig_candidates = list(inbox_dir.rglob(md_path.stem + ".*"))
        orig_candidates = [f for f in orig_candidates if f.suffix.lower() != ".md"]
        if orig_candidates:
            orig_src = orig_candidates[0]
            orig_dest = subject_dir / "02_Originals" / orig_src.name
            if not orig_dest.exists():
                shutil.copy2(orig_src, orig_dest)
                log.info("  Original: %s", orig_src.name)

        update_notebooklm_index(subject_dir, orig_name, cat, data, md_dest)

    log.info("Sortierung abgeschlossen: %s", subject_name)


# ── CLI ────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="HSG KI-Sortierer für K-OCR Output")
    parser.add_argument("--course", required=True, help="Kursname (z.B. tourismus)")
    parser.add_argument("--no-ai", action="store_true", help="Heuristische Sortierung (kein API-Key)")
    args = parser.parse_args()

    cfg_path = Path(__file__).parent / "courses" / f"{args.course}.json"
    if not cfg_path.exists():
        print(f"Kurs-Config nicht gefunden: {cfg_path}")
        sys.exit(1)

    course_cfg = json.loads(cfg_path.read_text())
    sort_course(course_cfg, use_ai=not args.no_ai)
