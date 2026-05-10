#!/usr/bin/env python3
"""
smart_convert.py — LUMINA PDF→Markdown, Hochleistungs-Edition
• GPU-beschleunigt via CUDA (TORCH_DEVICE=cuda)
• CHUNK_SIZE=10 → granulares Fortschritts-Feedback
• Timeout=3600s pro Chunk
• Skip-Logic: Chunk-Fehler → WhatsApp + weiter (kein Absturz)
• Checkpoint-System: Neustart setzt letzten fertigen Chunk fort
• status.json nach jedem Chunk aktualisiert
"""

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))

# ── .env laden ────────────────────────────────────────────────────────────────
_env_file = Path(__file__).parent / ".env"
if _env_file.exists():
    for _l in _env_file.read_text().splitlines():
        _l = _l.strip()
        if _l and not _l.startswith("#") and "=" in _l:
            k, v = _l.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

# ── Pfade ──────────────────────────────────────────────────────────────────────
MODULE_ROOT    = Path(__file__).resolve().parent   # K-OCR/
INPUT_DIR      = MODULE_ROOT / "Originals"
PROCESSING_DIR = MODULE_ROOT / "processing"
CHUNKS_DIR     = PROCESSING_DIR / "chunks"
OUTPUT_DIR     = MODULE_ROOT / "Working_Copies"
TEMP_DIR       = MODULE_ROOT / "Archive"
STATUS_FILE    = MODULE_ROOT / "status.json"
VENV_BIN       = Path(os.environ.get("VENV_BIN", str(Path.home() / "ki_pipeline_env_312" / "bin")))
MARKER_SINGLE  = str(VENV_BIN / "marker_single")
OPENCLAW       = str(Path.home() / ".npm-global" / "bin" / "openclaw")

CHUNK_SIZE     = 10          # Seiten pro Chunk — granulares Feedback
CHUNK_TIMEOUT  = 3600        # Sekunden pro Chunk — kein vorzeitiger Abbruch
WA_NUMBER      = "+41765607596"
WA_MIN_PAGES   = 100
SECS_PER_PAGE  = 90          # CPU-Modus: ~90s/Seite gemessen

# surya-ocr 0.17.x benötigt ~3.8 GB VRAM in float16 — GTX 970 hat 4 GB,
# zu knapp für Aktivierungen. marker läuft daher auf CPU (RAM ≫ 4 GB).
# Whisper nutzt GPU separat und ist viel kleiner.
MARKER_ENV = {
    **os.environ,
    "TORCH_DEVICE": "cpu",
}

# ── Mac Worker (Apple Silicon MPS) ────────────────────────────────────────────
MAC_WORKER_URL   = os.environ.get("K_WORKER_URL", "http://Raphys-Munkel-Mac-3.local:8080/convert")
MAC_WORKER_TOKEN = os.environ.get("K_WORKER_TOKEN", "")
MAC_TIMEOUT      = 300   # Sekunden — ~10 s/Seite × 10 Seiten + Puffer


# ── Logging ────────────────────────────────────────────────────────────────────
def _setup_logging():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(OUTPUT_DIR / "smart_convert.log", mode="a"),
        ],
    )

log = logging.getLogger(__name__)


# ── Verzeichnisse ──────────────────────────────────────────────────────────────
def ensure_dirs():
    for d in [INPUT_DIR, PROCESSING_DIR, CHUNKS_DIR, OUTPUT_DIR, TEMP_DIR]:
        d.mkdir(parents=True, exist_ok=True)


# ── GPU-Info ───────────────────────────────────────────────────────────────────
def check_gpu() -> str:
    try:
        import torch
        if torch.cuda.is_available():
            name = torch.cuda.get_device_name(0)
            vram = torch.cuda.get_device_properties(0).total_memory // (1024**2)
            msg = f"GPU: {name} ({vram} MB VRAM) — CUDA {torch.version.cuda}"
            log.info(f"  {msg}")
            return msg
        else:
            log.warning("  torch.cuda.is_available() = False — läuft auf CPU")
            return "CPU"
    except Exception as e:
        log.warning(f"  GPU-Check fehlgeschlagen: {e}")
        return "unbekannt"


# ── Status-JSON ────────────────────────────────────────────────────────────────
def write_status(state: str, file_name: str = "", current_page: int = 0,
                 total_pages: int = 0, start_time: float = 0.0,
                 error: str = "", chunk_info: str = "", skipped: int = 0):
    ppm = 0.0
    eta_min = 0
    if start_time and current_page > 0:
        elapsed_min = max((time.time() - start_time) / 60, 0.001)
        ppm = round(current_page / elapsed_min, 1)
        remaining = max(total_pages - current_page, 0)
        eta_min = round(remaining / ppm) if ppm > 0 else 0

    data = {
        "state": state,
        "file": file_name,
        "current_page": current_page,
        "total_pages": total_pages,
        "percent": round(current_page / total_pages * 100, 1) if total_pages else 0,
        "pages_per_min": ppm,
        "eta_min": eta_min,
        "chunk_info": chunk_info,
        "skipped_chunks": skipped,
        "error": error,
        "updated": datetime.now().isoformat(),
    }
    try:
        STATUS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    except Exception:
        pass


# ── WhatsApp ───────────────────────────────────────────────────────────────────
def send_whatsapp(msg: str):
    try:
        subprocess.run(
            [OPENCLAW, "message", "send", "--target", WA_NUMBER, "--message", msg],
            timeout=20, capture_output=True,
        )
        log.info(f"  WhatsApp: {msg[:80]}")
    except Exception as e:
        log.warning(f"  WhatsApp fehlgeschlagen: {e}")


def _eta_str(total_pages: int) -> str:
    mins = total_pages * SECS_PER_PAGE / 60
    return f"~{round(mins)} min" if mins < 60 else f"~{round(mins/60, 1)} h"


# ── PDF-Hilfsfunktionen ────────────────────────────────────────────────────────
def get_page_count(pdf_path: Path) -> int:
    try:
        from pypdf import PdfReader
        return len(PdfReader(str(pdf_path)).pages)
    except Exception as e:
        log.warning(f"Seitenzahl nicht lesbar ({pdf_path.name}): {e}")
        return 0


def extract_chunk(pdf_path: Path, start: int, end: int, out: Path):
    from pypdf import PdfReader, PdfWriter
    reader = PdfReader(str(pdf_path))
    writer = PdfWriter()
    for i in range(start, min(end, len(reader.pages))):
        writer.add_page(reader.pages[i])
    with open(out, "wb") as f:
        writer.write(f)


def run_marker_remote(pdf_path: Path, out_dir: Path) -> Path | None:
    """Sendet Chunk-PDF an den Mac-Worker (MPS). None → Fallback auf lokal."""
    if not MAC_WORKER_URL:
        return None
    try:
        import requests as _req
    except ImportError:
        log.warning("    'requests' fehlt — pip install requests")
        return None

    log.info(f"    → Mac-Worker ({MAC_WORKER_URL.split('/')[2]})")
    try:
        with open(pdf_path, "rb") as fh:
            resp = _req.post(
                MAC_WORKER_URL,
                files={"file": (pdf_path.name, fh, "application/pdf")},
                headers={"X-K-WORKER-TOKEN": MAC_WORKER_TOKEN},
                timeout=MAC_TIMEOUT,
            )
        resp.raise_for_status()
    except Exception as e:
        log.warning(f"    Mac-Worker nicht erreichbar ({type(e).__name__}) — lokaler Fallback")
        return None

    data = resp.json()
    if "error" in data:
        log.error(f"    Mac-Worker Fehler: {data['error']}")
        return None

    md_path = out_dir / f"{pdf_path.stem}.md"
    md_path.write_text(data["markdown"], encoding="utf-8")
    log.info(f"    Mac-Worker OK — {md_path.stat().st_size // 1024} KB")
    return md_path


def run_marker(pdf_path: Path, out_dir: Path) -> Path | None:
    result = subprocess.run(
        [MARKER_SINGLE, str(pdf_path), "--output_dir", str(out_dir)],
        capture_output=True, text=True,
        timeout=CHUNK_TIMEOUT,
        env=MARKER_ENV,
    )
    if result.returncode != 0:
        log.error(f"    marker Fehler (rc={result.returncode}): {result.stderr[:300]}")
        return None
    subdir = out_dir / pdf_path.stem
    if subdir.is_dir():
        found = list(subdir.glob("*.md"))
        if found:
            return found[0]
    log.error(f"    marker Output nicht gefunden in {subdir}")
    return None


# ── Checkpoint ─────────────────────────────────────────────────────────────────
def _cp_path(pdf_path: Path) -> Path:
    return PROCESSING_DIR / f"{pdf_path.stem}_checkpoint.json"


def load_checkpoint(pdf_path: Path) -> dict:
    p = _cp_path(pdf_path)
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except Exception:
        return {}


def save_checkpoint(pdf_path: Path, data: dict):
    try:
        _cp_path(pdf_path).write_text(json.dumps(data, indent=2))
    except Exception as e:
        log.warning(f"Checkpoint-Fehler: {e}")


def clear_checkpoint(pdf_path: Path):
    _cp_path(pdf_path).unlink(missing_ok=True)


# ── Kern-Konvertierung ─────────────────────────────────────────────────────────
def convert_pdf(pdf_path: Path) -> bool:
    stem = pdf_path.stem

    total_pages = get_page_count(pdf_path)
    if total_pages == 0:
        write_status("error", pdf_path.name, error="PDF nicht lesbar")
        return False

    total_chunks = (total_pages + CHUNK_SIZE - 1) // CHUNK_SIZE
    cp = load_checkpoint(pdf_path)
    completed: set[int]       = set(cp.get("completed_chunks", []))
    skipped_chunks: set[int]  = set(cp.get("skipped_chunks", []))
    chunk_md_files: dict[str, str] = cp.get("chunk_md_files", {})
    start_time: float          = cp.get("start_time", time.time())
    is_resume = bool(completed or skipped_chunks)

    if is_resume:
        log.info(f"Resume: {pdf_path.name} — {len(completed)}/{total_chunks} fertig, "
                 f"{len(skipped_chunks)} übersprungen")
    else:
        log.info(f"Start: {pdf_path.name} — {total_pages} Seiten, {total_chunks} Chunks à {CHUNK_SIZE}")
        start_time = time.time()
        if total_pages >= WA_MIN_PAGES:
            send_whatsapp(
                f"LUMINA: Großes Projekt gestartet — '{pdf_path.name}' "
                f"({total_pages} Seiten, {total_chunks} Chunks). ETA: {_eta_str(total_pages)}."
            )

    # Verwaiste Chunk-PDFs bereinigen
    for old in CHUNKS_DIR.glob(f"{stem}_chunk*.pdf"):
        old.unlink(missing_ok=True)

    def _save_cp():
        save_checkpoint(pdf_path, {
            "file": str(pdf_path),
            "total_pages": total_pages,
            "total_chunks": total_chunks,
            "completed_chunks": list(completed),
            "skipped_chunks": list(skipped_chunks),
            "chunk_md_files": chunk_md_files,
            "start_time": start_time,
        })

    _save_cp()

    # ── Chunk-Schleife ─────────────────────────────────────────────────────────
    for idx in range(total_chunks):
        if idx in completed or idx in skipped_chunks:
            continue

        page_start = idx * CHUNK_SIZE
        page_end   = min(page_start + CHUNK_SIZE, total_pages)
        chunk_label = f"Chunk {idx+1}/{total_chunks} (Seiten {page_start+1}–{page_end})"
        log.info(f"  {chunk_label}")

        write_status(
            "processing", pdf_path.name,
            page_start, total_pages, start_time,
            chunk_info=chunk_label,
            skipped=len(skipped_chunks),
        )

        chunk_pdf = CHUNKS_DIR / f"{stem}_chunk{idx:03d}.pdf"
        success   = False
        try:
            extract_chunk(pdf_path, page_start, page_end, chunk_pdf)
            md_file = (run_marker_remote(chunk_pdf, CHUNKS_DIR)
                       or run_marker(chunk_pdf, CHUNKS_DIR))
            if md_file:
                flat_md = CHUNKS_DIR / f"{stem}_chunk{idx:03d}.md"
                shutil.move(str(md_file), str(flat_md))
                shutil.rmtree(md_file.parent, ignore_errors=True)
                completed.add(idx)
                chunk_md_files[str(idx)] = str(flat_md)
                success = True
                log.info(f"    OK — {flat_md.stat().st_size // 1024} KB")
            else:
                log.warning(f"    Chunk {idx+1}: marker lieferte kein Output")

        except subprocess.TimeoutExpired:
            log.error(f"    Chunk {idx+1}: TIMEOUT nach {CHUNK_TIMEOUT}s")
            send_whatsapp(
                f"LUMINA: Chunk {idx+1}/{total_chunks} TIMEOUT "
                f"({pdf_path.name}). Überspringe, mache weiter."
            )
        except Exception as e:
            log.error(f"    Chunk {idx+1}: FEHLER — {e}")
            send_whatsapp(
                f"LUMINA: Chunk {idx+1}/{total_chunks} fehlgeschlagen "
                f"({pdf_path.name}): {str(e)[:80]}. Mache weiter."
            )
        finally:
            chunk_pdf.unlink(missing_ok=True)

        if not success:
            skipped_chunks.add(idx)

        _save_cp()
        write_status(
            "processing", pdf_path.name,
            page_end, total_pages, start_time,
            chunk_info=chunk_label,
            skipped=len(skipped_chunks),
        )

    # ── Zusammenführen ─────────────────────────────────────────────────────────
    if not completed:
        log.error(f"Alle Chunks fehlgeschlagen für {pdf_path.name}")
        write_status("error", pdf_path.name, 0, total_pages, start_time,
                     error="Alle Chunks fehlgeschlagen",
                     skipped=len(skipped_chunks))
        return False

    parts = []
    for idx in sorted(completed):
        p = Path(chunk_md_files.get(str(idx), ""))
        if p.exists():
            parts.append(p.read_text(encoding="utf-8"))

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    final_out = OUTPUT_DIR / f"{stem}_{timestamp}.md"
    final_out.write_text("\n\n---\n\n".join(parts), encoding="utf-8")

    skipped_note = f", {len(skipped_chunks)} Chunks übersprungen" if skipped_chunks else ""
    elapsed = round((time.time() - start_time) / 60)
    log.info(f"  Fertig: {final_out.name} "
             f"({len(parts)}/{total_chunks} Chunks{skipped_note}, "
             f"{final_out.stat().st_size // 1024} KB, {elapsed} min)")

    for idx in completed:
        Path(chunk_md_files.get(str(idx), "")).unlink(missing_ok=True)
    clear_checkpoint(pdf_path)

    write_status("done", pdf_path.name, total_pages, total_pages, start_time,
                 skipped=len(skipped_chunks))

    if total_pages >= WA_MIN_PAGES:
        send_whatsapp(
            f"LUMINA: '{pdf_path.name}' abgeschlossen in {elapsed} min"
            f"{skipped_note}. Download bereit."
        )

    return True


# ── Archivierung ───────────────────────────────────────────────────────────────
def archive(pdf_path: Path, success: bool):
    prefix = "done" if success else "failed"
    dest = TEMP_DIR / f"{prefix}_{pdf_path.name}"
    try:
        if pdf_path.exists():
            pdf_path.rename(dest)
    except Exception as e:
        log.warning(f"Archivierung fehlgeschlagen ({pdf_path.name}): {e}")


# ── Recovery beim Start ────────────────────────────────────────────────────────
def recover_processing_dir():
    leftover = list(PROCESSING_DIR.glob("*.pdf"))
    if not leftover:
        return
    log.warning(f"Recovery: {len(leftover)} Datei(en) in processing/ gefunden")
    for pdf in leftover:
        cp = load_checkpoint(pdf)
        done = len(cp.get("completed_chunks", []))
        total = cp.get("total_chunks", "?")
        log.info(f"  {'Setze fort' if cp else 'Starte neu'}: {pdf.name} ({done}/{total})")
        try:
            success = convert_pdf(pdf)
        except Exception as e:
            log.error(f"Kritischer Fehler bei Recovery {pdf.name}: {e}", exc_info=True)
            success = False
        archive(pdf, success)


# ── Watch-Modus ────────────────────────────────────────────────────────────────
def watch_mode():
    gpu_info = check_gpu()
    log.info(f"LUMINA-OCR bereit | {gpu_info} | CHUNK={CHUNK_SIZE} | TIMEOUT={CHUNK_TIMEOUT}s")
    write_status("idle")
    while True:
        pdfs = sorted(INPUT_DIR.glob("*.[pP][dD][fF]"))
        for pdf in pdfs:
            dest = PROCESSING_DIR / pdf.name
            try:
                pdf.rename(dest)
            except Exception as e:
                log.warning(f"Verschieben fehlgeschlagen ({pdf.name}): {e}")
                continue
            try:
                success = convert_pdf(dest)
            except Exception as e:
                log.error(f"Kritischer Fehler bei {dest.name}: {e}", exc_info=True)
                write_status("error", dest.name, error=f"Unbehandelt: {type(e).__name__}: {e}")
                success = False
            archive(dest, success)
        if not pdfs:
            write_status("idle")
        time.sleep(5)


def process_all():
    check_gpu()
    pdfs = sorted(INPUT_DIR.glob("*.[pP][dD][fF]"))
    if not pdfs:
        log.info("Keine PDFs in ocr_input.")
        return
    for pdf in pdfs:
        dest = PROCESSING_DIR / pdf.name
        pdf.rename(dest)
        success = convert_pdf(dest)
        archive(dest, success)


if __name__ == "__main__":
    ensure_dirs()
    _setup_logging()
    recover_processing_dir()
    if "--watch" in sys.argv:
        watch_mode()
    else:
        process_all()
