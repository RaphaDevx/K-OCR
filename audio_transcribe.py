#!/usr/bin/env python3
"""
audio_transcribe.py - Audio to Markdown Transcription via Whisper
Watches Lumina_Transcript/audio_input, saves .md to Working_Copies/
"""

import sys
import signal
import time
import logging
import shutil
from pathlib import Path
from datetime import datetime

signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))

# Paths — module-relative so the script works regardless of home directory
MODULE_ROOT = Path(__file__).resolve().parent   # modules/Lumina_Transcript/
AUDIO_INPUT = MODULE_ROOT / "audio_input"
OUTPUT_DIR  = MODULE_ROOT / "Working_Copies"
TEMP_DIR    = MODULE_ROOT / "Archive"

WHISPER_MODEL = "base"

SUPPORTED_FORMATS = {".mp3", ".mp4", ".wav", ".m4a", ".ogg", ".flac", ".webm", ".mkv"}

log = logging.getLogger(__name__)


def _setup_logging():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(OUTPUT_DIR / "audio_transcribe.log", mode="a"),
        ],
    )


def ensure_dirs():
    for d in [AUDIO_INPUT, OUTPUT_DIR, TEMP_DIR]:
        d.mkdir(parents=True, exist_ok=True)


def load_whisper_model():
    try:
        import whisper
        log.info(f"Loading Whisper model: {WHISPER_MODEL} (device: cpu)")
        model = whisper.load_model(WHISPER_MODEL, device="cpu")
        log.info("Whisper model loaded successfully.")
        return model
    except ImportError:
        log.error("openai-whisper not installed. Run: pip install openai-whisper")
        sys.exit(1)
    except Exception as e:
        log.error(f"Failed to load Whisper model: {e}")
        sys.exit(1)


def transcribe_audio(model, audio_path: Path) -> bool:
    """Transcribe an audio file and save as Markdown."""
    log.info(f"Transcribing: {audio_path.name}")
    try:
        result = model.transcribe(str(audio_path), fp16=False)
        text = result.get("text", "").strip()
        language = result.get("language", "unknown")

        if not text:
            log.warning(f"  No transcription result for {audio_path.name}")
            return False

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_file = OUTPUT_DIR / f"{audio_path.stem}_{timestamp}.md"

        # Format as Markdown
        md_content = f"""# Transkription: {audio_path.name}

**Datum:** {datetime.now().strftime("%d.%m.%Y %H:%M:%S")}
**Modell:** Whisper {WHISPER_MODEL}
**Sprache erkannt:** {language}
**Quelldatei:** `{audio_path.name}`

---

## Inhalt

{text}
"""
        output_file.write_text(md_content, encoding="utf-8")
        log.info(f"  -> {output_file.name} (Sprache: {language}, {len(text)} Zeichen)")
        return True

    except Exception as e:
        log.error(f"  Transcription failed for {audio_path.name}: {e}")
        return False


def archive_audio(audio_path: Path):
    """Move processed audio file to ocr_temp/done_<name>."""
    try:
        audio_path.rename(TEMP_DIR / f"done_{audio_path.name}")
    except Exception as e:
        log.warning(f"Could not archive {audio_path.name}: {e}")


def process_all_audio(model):
    audio_files = [
        f for f in AUDIO_INPUT.iterdir()
        if f.is_file() and f.suffix.lower() in SUPPORTED_FORMATS
    ]
    if not audio_files:
        log.info("No audio files found in audio_input.")
        return
    log.info(f"Found {len(audio_files)} audio file(s) to process.")
    for audio in sorted(audio_files):
        success = transcribe_audio(model, audio)
        archive_audio(audio)
        if not success:
            log.warning(f"  Failed: {audio.name}")


def watch_mode(model):
    log.info(f"Watching {AUDIO_INPUT} for audio files (Ctrl+C to stop)...")
    processed: set = set()
    while True:
        files = {
            f for f in AUDIO_INPUT.iterdir()
            if f.is_file() and f.suffix.lower() in SUPPORTED_FORMATS
        }
        for audio in sorted(files - processed):
            time.sleep(1)  # wait for file to finish writing
            transcribe_audio(model, audio)
            archive_audio(audio)
            processed.add(audio)
        time.sleep(5)


if __name__ == "__main__":
    ensure_dirs()
    _setup_logging()
    model = load_whisper_model()

    if "--watch" in sys.argv:
        watch_mode(model)
    else:
        process_all_audio(model)
