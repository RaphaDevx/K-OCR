# K-OCR

Vollautomatische KI-Pipeline: Dokumente aus der Inbox → Markdown → NotebookLM.

Unterstützte Formate: **PDF, DOCX, PPTX, RTF, ODT, TXT, M4A/MP3/WAV**

## Architektur

```
01_Inbox/ (Google Drive sync via rclone)
    │
    ├─ ocr_convert.py        PDF/DOCX/PPTX/RTF → Markdown
    ├─ smart_convert.py      PDF → Markdown via marker-pdf (GPU/CPU)
    ├─ audio_transcribe.py   Audio → Markdown via Whisper
    │
    ▼
K-OCR/output/{kurs}/        Flat Markdown-Dateien
    │
    ├─ hsg_sorter.py         KI-Sortierung (Claude Haiku)
    │   ├─ Klassifizierung → Vorlesungsfolien/Literatur/Aufgaben/Notizen/Audio
    │   ├─ Executive Summary (2-3 Sätze, tokeneffizient)
    │   └─ BibTeX-Zitation (Zotero/LaTeX-ready)
    │
    ▼
FS26/{Fach}/
    ├─ 02_Originals/         Unveränderte Originaldateien
    ├─ 03_Vorlesungsfolien/  Working Copies (MD mit Frontmatter)
    ├─ 04_Literatur/
    ├─ 05_Aufgaben/
    ├─ 06_Notizen/
    ├─ 07_Audio/
    └─ notebooklm_sources.md Quellen-Index für NotebookLM
    │
    ├─ pipeline.mjs          NotebookLM Upload (Gist → ?addSource=true)
    └─ create_notebook.mjs   Neues NotebookLM Notebook erstellen
```

## Setup

### 1. Python-Umgebung

```bash
python3.12 -m venv ~/ki_pipeline_env_312
source ~/ki_pipeline_env_312/bin/activate
pip install torch==2.5.1+cu121 torchvision==0.20.1+cu121 \
    --index-url https://download.pytorch.org/whl/cu121
pip install -r requirements.txt
```

### 2. .env konfigurieren

```bash
cp .env.example .env
# ANTHROPIC_API_KEY eintragen
```

### 3. Kurs-Config anlegen

`courses/tourismus.json` als Vorlage:

```json
{
  "course_name": "Tourismus KuSo",
  "local_inbox": "/path/to/FS26/Tourismus KuSo/01_Inbox",
  "ocr_output": "/path/to/K-OCR/output/tourismus",
  "notebook_id": "...",
  "notebook_name": "Tourismus KuSo"
}
```

## Workflow

```bash
# 1. OCR: Inbox → Markdown
python ocr_convert.py /pfad/zur/inbox/ output/tourismus/

# 2. KI-Sortierung + Anreicherung
python hsg_sorter.py --course tourismus

# 3. NotebookLM Upload (optional)
DISPLAY=:10 node pipeline.mjs --course tourismus
```

## PM2 Dauerbetrieb

```bash
pm2 start ecosystem.config.js --only LUMINA-OCR,LUMINA-Whisper,upload-server
pm2 save && pm2 startup
```

## Dienste

| Dienst | Datei | Funktion |
|---|---|---|
| `LUMINA-OCR` | `smart_convert.py` | PDF → MD via marker-pdf (Chunk + Checkpoint) |
| `LUMINA-Whisper` | `audio_transcribe.py` | Audio → MD via Whisper |
| `upload-server` | `upload_server/server.js` | Web-Upload UI auf Port 3002 |
| `hsg_sorter.py` | — | KI-Sortierung nach OCR |
| `pipeline.mjs` | — | Autonomer NotebookLM Upload |
