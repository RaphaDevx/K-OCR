const express    = require("express");
const multer     = require("multer");
const path       = require("path");
const fs         = require("fs");
const crypto     = require("crypto");
const { execSync } = require("child_process");

const app  = express();
const PORT = process.env.PORT || 3002;
const HOST = "0.0.0.0";

// ─── Paths ─────────────────────────────────────────────────────────────────
// All relative to modules/Lumina_Transcript/ — works after git clone anywhere.
const MODULE_ROOT    = path.resolve(__dirname, "..");
const ORIGINALS      = path.join(MODULE_ROOT, "Originals");       // upload destination
const AUDIO_INPUT    = path.join(MODULE_ROOT, "audio_input");
const WORKING_COPIES = path.join(MODULE_ROOT, "Working_Copies");  // converted .md files
const ARCHIVE        = path.join(MODULE_ROOT, "Archive");          // done/failed originals
const STATUS_FILE    = path.join(MODULE_ROOT, "status.json");
const WORKERS_FILE   = path.join(MODULE_ROOT, "workers.json");    // registered compute nodes

[ORIGINALS, AUDIO_INPUT, WORKING_COPIES, ARCHIVE].forEach((d) =>
  fs.mkdirSync(d, { recursive: true })
);

// ─── Worker Registry ───────────────────────────────────────────────────────
function loadWorkers() {
  try {
    return fs.existsSync(WORKERS_FILE)
      ? JSON.parse(fs.readFileSync(WORKERS_FILE, "utf8"))
      : [];
  } catch { return []; }
}

function saveWorkers(list) {
  fs.writeFileSync(WORKERS_FILE, JSON.stringify(list, null, 2));
}

// Verify a worker token against stored hash
function verifyWorkerToken(token) {
  const serverToken = process.env.LUMINA_MAC_TOKEN;
  if (!serverToken) return true; // token auth not configured
  return crypto.createHash("sha256").update(token).digest("hex") ===
         crypto.createHash("sha256").update(serverToken).digest("hex");
}

// ─── Multer ────────────────────────────────────────────────────────────────
const AUDIO_FORMATS = new Set([".mp3", ".mp4", ".wav", ".m4a", ".ogg", ".flac", ".webm", ".mkv"]);

const storage = multer.diskStorage({
  destination(req, file, cb) {
    const ext = path.extname(file.originalname).toLowerCase();
    cb(null, AUDIO_FORMATS.has(ext) ? AUDIO_INPUT : ORIGINALS);
  },
  filename(req, file, cb) {
    cb(null, `${Date.now()}_${file.originalname}`);
  },
});

const upload = multer({ storage, limits: { fileSize: 500 * 1024 * 1024 } });

app.use(express.json());
app.use(express.static(path.join(__dirname, "public")));

// ─── Health ────────────────────────────────────────────────────────────────
app.get("/health", (req, res) =>
  res.json({ status: "ok", port: PORT, host: HOST, module: "Lumina_Transcript" })
);

// ─── Upload ────────────────────────────────────────────────────────────────
app.post("/upload", upload.any(), (req, res) => {
  if (!req.files?.length) return res.status(400).json({ error: "No files received" });
  const course = ((req.body?.course ?? req.query?.course) || "").toString().trim();
  const result = req.files.map((f) => ({
    name:   f.originalname,
    saved:  f.filename,
    stem:   path.basename(f.filename, path.extname(f.filename)),
    dest:   f.destination,
    size:   f.size,
    course,
  }));
  // Write .meta.json alongside the file so smart_convert can tag the output
  if (course && result[0]) {
    const metaPath = path.join(result[0].dest, `${result[0].saved}.meta.json`);
    fs.writeFileSync(metaPath, JSON.stringify({
      course,
      originalName: result[0].name,
      uploadedAt:   new Date().toISOString(),
    }));
  }
  console.log(`[upload] ${result.length} file(s) course="${course}" → ${result[0]?.dest}`);
  res.json({ received: result.length, files: result });
});

// ─── Conversion Status ─────────────────────────────────────────────────────
app.get("/status", (req, res) => {
  try {
    const data = fs.existsSync(STATUS_FILE)
      ? JSON.parse(fs.readFileSync(STATUS_FILE, "utf8"))
      : { state: "idle", file: "", current_page: 0, total_pages: 0,
          percent: 0, pages_per_min: 0, eta_min: 0, error: "" };
    res.json(data);
  } catch {
    res.status(500).json({ error: "Status file unreadable" });
  }
});
app.get("/api/status", (req, res) => res.redirect("/status"));  // legacy alias

// ─── Working Copies (converted .md files) ─────────────────────────────────
app.get("/working_copies", (req, res) => {
  const files = fs.existsSync(WORKING_COPIES)
    ? fs.readdirSync(WORKING_COPIES).filter((f) => f.endsWith(".md"))
    : [];
  res.json({ files });
});
app.get("/outputs", (req, res) => res.redirect("/working_copies")); // legacy alias

// ─── Originals Queue ───────────────────────────────────────────────────────
app.get("/files", (req, res) => {
  res.json({
    originals:   fs.existsSync(ORIGINALS)   ? fs.readdirSync(ORIGINALS)   : [],
    audio_input: fs.existsSync(AUDIO_INPUT) ? fs.readdirSync(AUDIO_INPUT) : [],
  });
});

// ─── Job Status (poll by original file stem) ──────────────────────────────
// stem = filename without extension, e.g. "1746700000000_lecture"
// Returns { done, output? } — output is the .md filename when done.
app.get("/job-status", (req, res) => {
  const stem = ((req.query.stem ?? "")).toString().trim();
  if (!stem) return res.status(400).json({ error: "stem required" });

  const outputFiles = fs.existsSync(WORKING_COPIES)
    ? fs.readdirSync(WORKING_COPIES).filter(
        (f) => f.endsWith(".md") && f.startsWith(stem)
      )
    : [];

  if (outputFiles.length > 0) {
    return res.json({ done: true, output: outputFiles[0], stem });
  }

  let status = { state: "idle", file: "", percent: 0 };
  try {
    if (fs.existsSync(STATUS_FILE)) {
      Object.assign(status, JSON.parse(fs.readFileSync(STATUS_FILE, "utf8")));
    }
  } catch {}

  const currentStem = path.basename(
    status.file || "",
    path.extname(status.file || "")
  );
  const isActive = currentStem === stem;

  res.json({
    done:      false,
    stem,
    state:     status.state,
    isActive,
    percent:   isActive ? (status.percent ?? 0) : null,
    queueFile: status.file,
  });
});

// ─── Download a Working Copy ───────────────────────────────────────────────
app.get("/working_copies/:filename", (req, res) => {
  const file = path.join(WORKING_COPIES, path.basename(req.params.filename));
  if (!fs.existsSync(file)) return res.status(404).json({ error: "File not found" });
  res.setHeader("Content-Type", "text/markdown; charset=utf-8");
  res.sendFile(file);
});

// ─── PM2 Processes ────────────────────────────────────────────────────────
app.get("/processes", (req, res) => {
  try {
    const raw  = execSync("pm2 jlist 2>/dev/null", { timeout: 3000 }).toString();
    const list = JSON.parse(raw).map((p) => ({
      name:     p.name,
      status:   p.pm2_env?.status ?? "unknown",
      uptime:   p.pm2_env?.pm_uptime,
      memory:   p.monit?.memory,
      cpu:      p.monit?.cpu,
      restarts: p.pm2_env?.restart_time,
    }));
    res.json({ processes: list });
  } catch {
    res.json({ processes: [], error: "PM2 not reachable" });
  }
});

// ─── Worker Registry ──────────────────────────────────────────────────────
// GET  /workers           → list all registered workers + live health
// POST /workers/register  → worker calls this on startup to announce itself
// GET  /mac-worker        → legacy alias for first registered worker

app.get("/workers", async (req, res) => {
  const workers = loadWorkers();
  const checked = await Promise.all(workers.map(async (w) => {
    try {
      const ctrl = new AbortController();
      setTimeout(() => ctrl.abort(), 3000);
      const r = await fetch(`${w.url}/health`, { signal: ctrl.signal });
      const data = await r.json();
      return { ...w, online: true, ...data };
    } catch {
      return { ...w, online: false };
    }
  }));
  res.json({ workers: checked });
});

app.post("/workers/register", (req, res) => {
  const { name, url, capabilities = [], token_hash } = req.body ?? {};
  if (!url) return res.status(400).json({ error: "url required" });

  // Verify token if LUMINA_MAC_TOKEN is configured
  if (process.env.LUMINA_MAC_TOKEN && token_hash) {
    const expected = crypto.createHash("sha256")
      .update(process.env.LUMINA_MAC_TOKEN).digest("hex");
    if (token_hash !== expected) {
      return res.status(401).json({ error: "Invalid token" });
    }
  }

  const workers = loadWorkers().filter((w) => w.url !== url); // dedupe by URL
  const entry   = { name: name || url, url, capabilities, registeredAt: new Date().toISOString() };
  workers.push(entry);
  saveWorkers(workers);
  console.log(`[workers] Registered: ${entry.name} @ ${url}`);
  res.json({ ok: true, worker: entry });
});

// Legacy single-worker endpoint
app.get("/mac-worker", async (req, res) => {
  const workers = loadWorkers();
  const target  = workers[0]?.url || process.env.MAC_WORKER_URL || "http://localhost:8080";
  try {
    const ctrl = new AbortController();
    setTimeout(() => ctrl.abort(), 3000);
    const r    = await fetch(`${target}/health`, { signal: ctrl.signal });
    const data = await r.json();
    res.json({ online: true, url: target, ...data });
  } catch {
    res.json({ online: false, url: target });
  }
});

// ─── NotebookLM Routes ─────────────────────────────────────────────────────
try {
  const nlmRoutes = require("../notebooklm/routes");
  app.use("/notebooklm", nlmRoutes);
  console.log("[notebooklm] Routes mounted at /notebooklm");
} catch (e) {
  // NotebookLM connector is optional — skip if not installed
  app.use("/notebooklm", (req, res) =>
    res.status(503).json({
      error: "NotebookLM connector not installed",
      hint: "cd modules/Lumina_Transcript/notebooklm && npm install",
    })
  );
}

// ─── Start ─────────────────────────────────────────────────────────────────
app.listen(PORT, HOST, () => {
  console.log(`[Lumina_Transcript] Upload-Server → http://${HOST}:${PORT}`);
  console.log(`  Originals      → ${ORIGINALS}`);
  console.log(`  Working_Copies → ${WORKING_COPIES}`);
  console.log(`  Audio-Input    → ${AUDIO_INPUT}`);
});
