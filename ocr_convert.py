#!/usr/bin/env python3
"""
K-OCR — File to Markdown converter
PDF  → marker_single (OCR, CPU fallback to pdftotext)
DOCX/PPTX/RTF/ODT → pandoc
TXT/MD → passthrough copy
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

VENV_BIN = Path(os.environ.get("VENV_BIN", str(Path.home() / "ki_pipeline_env_312" / "bin")))
MARKER_SINGLE = str(VENV_BIN / "marker_single")
MARKER_ENV = {**os.environ, "TORCH_DEVICE": "cpu"}

# K_OCR_FAST=1 → skip marker_single, use pdftotext only (fast, lower quality)
FAST_MODE = os.environ.get("K_OCR_FAST", "0") == "1" or "--fast" in sys.argv

SKIP_EXTS   = {".m4a", ".mp3", ".mp4", ".wav", ".mov", ".jpg", ".jpeg", ".png", ".gif", ".zip", ".tar"}
PDF_EXTS    = {".pdf"}
PANDOC_EXTS = {".docx", ".rtf", ".odt", ".doc"}
PPTX_EXTS   = {".pptx", ".ppt"}
TEXT_EXTS   = {".txt"}


def convert_pdf_marker(src: Path, out_dir: Path) -> Path | None:
    tmp = out_dir / "_marker_tmp"
    tmp.mkdir(exist_ok=True)
    try:
        result = subprocess.run(
            [MARKER_SINGLE, str(src), "--output_dir", str(tmp)],
            capture_output=True, text=True, timeout=3600, env=MARKER_ENV,
        )
        if result.returncode != 0:
            print(f"    marker rc={result.returncode}: {result.stderr[:200]}", file=sys.stderr)
            return None
        # marker places output in tmp/{stem}/{stem}.md
        subdir = tmp / src.stem
        mds = list(subdir.glob("*.md")) if subdir.is_dir() else []
        if not mds:
            return None
        dest = out_dir / f"{src.stem}.md"
        shutil.move(str(mds[0]), str(dest))
        return dest
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def convert_pdf_pdftotext(src: Path, out_dir: Path) -> Path | None:
    try:
        text = subprocess.check_output(
            ["pdftotext", str(src), "-"], timeout=60, stderr=subprocess.DEVNULL
        ).decode("utf-8", errors="replace")
        if len(text.strip()) < 50:
            return None
        dest = out_dir / f"{src.stem}.md"
        dest.write_text(f"# {src.stem}\n\n{text}", encoding="utf-8")
        return dest
    except Exception as e:
        print(f"    pdftotext failed: {e}", file=sys.stderr)
        return None


def convert_pandoc(src: Path, out_dir: Path) -> Path | None:
    dest = out_dir / f"{src.stem}.md"
    result = subprocess.run(
        ["pandoc", str(src), "-o", str(dest), "--wrap=none"],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        print(f"    pandoc rc={result.returncode}: {result.stderr[:200]}", file=sys.stderr)
        return None
    return dest if dest.exists() else None


def convert_pptx(src: Path, out_dir: Path) -> Path | None:
    try:
        from pptx import Presentation
        prs = Presentation(str(src))
        lines = [f"# {src.stem}\n"]
        for i, slide in enumerate(prs.slides, 1):
            lines.append(f"\n## Slide {i}\n")
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text.strip():
                    lines.append(shape.text.strip())
        content = "\n".join(lines)
        if len(content.strip()) < 20:
            return None
        dest = out_dir / f"{src.stem}.md"
        dest.write_text(content, encoding="utf-8")
        return dest
    except Exception as e:
        print(f"    python-pptx error: {e}", file=sys.stderr)
        return None


def convert_txt(src: Path, out_dir: Path) -> Path:
    dest = out_dir / f"{src.stem}.md"
    shutil.copy2(str(src), str(dest))
    return dest


def convert_file(src: Path, out_dir: Path) -> tuple[bool, str]:
    ext = src.suffix.lower()

    if ext in SKIP_EXTS:
        return False, "skipped (audio/binary)"

    out_dir.mkdir(parents=True, exist_ok=True)
    dest_check = out_dir / f"{src.stem}.md"
    if dest_check.exists():
        return True, f"already done → {dest_check.name}"

    if ext in PDF_EXTS:
        if not FAST_MODE:
            result = convert_pdf_marker(src, out_dir)
            if result:
                return True, f"marker → {result.name} ({result.stat().st_size // 1024} KB)"
        result = convert_pdf_pdftotext(src, out_dir)
        if result:
            mode = "pdftotext" if FAST_MODE else "pdftotext fallback"
            return True, f"{mode} → {result.name}"
        return False, "PDF: pdftotext failed"

    if ext in PANDOC_EXTS:
        result = convert_pandoc(src, out_dir)
        return (True, f"pandoc → {result.name}") if result else (False, "pandoc failed")

    if ext in PPTX_EXTS:
        result = convert_pptx(src, out_dir)
        return (True, f"pptx → {result.name}") if result else (False, "pptx extraction failed")

    if ext in TEXT_EXTS:
        result = convert_txt(src, out_dir)
        return True, f"copy → {result.name}"

    if ext == ".md":
        shutil.copy2(str(src), str(out_dir / src.name))
        return True, "copy (already MD)"

    return False, f"unsupported extension: {ext}"


def convert_directory(src_dir: Path, out_dir: Path) -> dict:
    src_dir = Path(src_dir)
    out_dir = Path(out_dir)
    results = {"converted": [], "skipped": [], "failed": []}

    all_files = sorted(f for f in src_dir.rglob("*") if f.is_file())
    print(f"Found {len(all_files)} files in {src_dir}")

    for src in all_files:
        rel = src.relative_to(src_dir)
        dest_subdir = out_dir / rel.parent
        print(f"\n[{src.suffix.upper() or '?'}] {rel}")
        ok, msg = convert_file(src, dest_subdir)
        print(f"  → {msg}")
        if ok:
            results["converted"].append({"file": str(rel), "msg": msg})
        elif "skip" in msg.lower() or "audio" in msg.lower() or "binary" in msg.lower():
            results["skipped"].append(str(rel))
        else:
            results["failed"].append({"file": str(rel), "error": msg})

    return results


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(f"Usage: {sys.argv[0]} <input_dir_or_file> <output_dir>")
        sys.exit(1)

    src = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])

    if src.is_file():
        out_dir.mkdir(parents=True, exist_ok=True)
        ok, msg = convert_file(src, out_dir)
        print(f"{'✓' if ok else '✗'} {msg}")
        sys.exit(0 if ok else 1)
    elif src.is_dir():
        results = convert_directory(src, out_dir)
        n_ok = len(results["converted"])
        n_skip = len(results["skipped"])
        n_fail = len(results["failed"])
        print(f"\n{'='*60}")
        print(f"✓ {n_ok} converted  ⏭  {n_skip} skipped  ✗ {n_fail} failed")
        if results["failed"]:
            print("\nFailed files:")
            for f in results["failed"]:
                print(f"  • {f['file']}: {f['error']}")
        # Output JSON for pipeline.mjs to parse
        print("\nJSON_RESULTS:" + json.dumps(results))
    else:
        print(f"Not found: {src}", file=sys.stderr)
        sys.exit(1)
