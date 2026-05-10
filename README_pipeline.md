# K-OCR — Autonomer Kurs-Upload zu NotebookLM

Vollautomatischer Workflow: Google Drive Inbox → OCR/Konvertierung → NotebookLM.

Basiert auf dem bewährten NotebookLM-Upload-System aus K-NotebookLM (Gist-Trick + `?addSource=true`).

## Funktionsweise

```
Google Drive (Kurs-Inbox)
    ↓ rclone sync
Lokaler Inbox-Ordner  (Originale bleiben erhalten)
    ↓ ocr_convert.py
Markdown-Dateien (K-OCR/output/{kurs}/)
  PDF  → marker_single OCR  (Fallback: pdftotext)
  DOCX/PPTX/RTF → pandoc
  TXT  → Kopie
    ↓ pipeline.mjs
GitHub Gist (secret, raw URL)
    ↓ ?addSource=true + Playwright
NotebookLM Notebook
```

## Neuen Kurs einrichten (3 Schritte)

### 1. Course-Config erstellen

```bash
cp K-OCR/courses/tourismus.json K-OCR/courses/marketing.json
# anpassen: course_name, drive_path, local_inbox, ocr_output
```

### 2. Neues NotebookLM-Notebook erstellen

```bash
DISPLAY=:10 node K-OCR/create_notebook.mjs --name "Marketing" --course marketing
# → speichert notebook_id automatisch in courses/marketing.json
```

### 3. Pipeline starten

```bash
DISPLAY=:10 node K-OCR/pipeline.mjs --course marketing
```

Fertig — alle Dokumente sind als Quellen im NotebookLM Notebook.

## Pipeline-Flags

| Flag | Bedeutung |
|------|-----------|
| `--course <name>` | Kurs-Config aus `courses/<name>.json` |
| `--skip-sync` | Drive-Sync überspringen |
| `--skip-ocr` | OCR überspringen (existierende MDs nutzen) |
| `--skip-upload` | Nur sync + OCR, kein NotebookLM-Upload |

## Kurs-Config Felder (`courses/*.json`)

| Feld | Erklärung |
|------|-----------|
| `course_name` | Anzeigename |
| `drive_path` | Pfad in Google Drive (relativ zu Remote-Root) |
| `local_inbox` | Lokaler Pfad der Inbox (Originale) |
| `ocr_output` | Wo die konvertierten MD-Dateien landen |
| `notebook_id` | NotebookLM Notebook-ID (aus der URL) |
| `notebook_name` | Notebook-Name |
| `uploaded_log` | JSON-Log der hochgeladenen Dateien |
| `skip_extensions` | Dateiendungen überspringen (z.B. `.m4a`) |

## Auth abgelaufen?

```bash
DISPLAY=:10 node K-NotebookLM/auth_relogin.mjs
```

## Dateien

| Datei | Zweck |
|-------|-------|
| `pipeline.mjs` | Hauptskript — vollständiger Workflow |
| `create_notebook.mjs` | Erstellt neues NotebookLM-Notebook |
| `ocr_convert.py` | OCR/Konvertierung (marker + pandoc) |
| `config.json` | Globale Einstellungen (Chrome, GitHub, rclone) |
| `courses/*.json` | Pro-Kurs-Konfiguration |
| `output/{kurs}/` | Konvertierte MD-Dateien |
| `output/{kurs}/.uploaded.json` | Upload-Log |

## Voraussetzungen

- `rclone` konfiguriert als `gdrive-sara:` Remote
- `gh` CLI eingeloggt (RaphaDevx Account)
- `marker_single` in `/home/raphael/ki_pipeline_env_312/bin/`
- `pandoc` installiert
- Chrome + Patchright für Browser-Automation
- Session-State in `/home/raphael/.local/share/notebooklm-mcp/`
