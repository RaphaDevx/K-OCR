#!/usr/bin/env node
/**
 * K-OCR Pipeline — Autonomous Course → NotebookLM workflow
 *
 * Steps:
 *   1. rclone sync: Google Drive → local inbox (originals preserved)
 *   2. OCR/convert all files to Markdown via ocr_convert.py
 *   3. Create secret GitHub Gist for each new MD file
 *   4. Add Gist URLs to NotebookLM via ?addSource=true dialog
 *
 * Setup (first time per course):
 *   DISPLAY=:10 node K-OCR/create_notebook.mjs --name "Tourismus KuSo" --course tourismus
 *
 * Run full pipeline:
 *   DISPLAY=:10 node K-OCR/pipeline.mjs --course tourismus
 *
 * Flags:
 *   --skip-sync     skip rclone download
 *   --skip-ocr      skip OCR step (use existing MDs in output dir)
 *   --skip-upload   dry run: sync + OCR only, no NotebookLM
 */

import pkg from '/home/raphael/.npm/_npx/16baa19dd5d31de6/node_modules/patchright/index.js';
const { chromium } = pkg;
import { readFileSync, writeFileSync, existsSync, mkdirSync, readdirSync } from 'fs';
import { join, basename, dirname } from 'path';
import { fileURLToPath } from 'url';
import { execSync } from 'child_process';

const __dir = dirname(fileURLToPath(import.meta.url));

// ── Args ──────────────────────────────────────────────────────────────────────
const args = process.argv.slice(2);
function argVal(flag) {
  const i = args.indexOf(flag);
  return i !== -1 ? args[i + 1] : null;
}
const courseName = argVal('--course') || 'tourismus';
const skipSync   = args.includes('--skip-sync');
const skipOcr    = args.includes('--skip-ocr');
const skipUpload = args.includes('--skip-upload');

// ── Load configs ───────────────────────────────────────────────────────────────
const GLOBAL_CFG = JSON.parse(readFileSync(join(__dir, 'config.json'), 'utf-8'));
const COURSE_CFG = JSON.parse(readFileSync(join(__dir, 'courses', `${courseName}.json`), 'utf-8'));

if (!COURSE_CFG.notebook_id && !skipUpload) {
  console.error(`\n✗ notebook_id fehlt in courses/${courseName}.json`);
  console.error(`  Zuerst ausführen:`);
  console.error(`  DISPLAY=:10 node K-OCR/create_notebook.mjs --name "${COURSE_CFG.notebook_name}" --course ${courseName}`);
  process.exit(1);
}

const NOTEBOOK_URL = `https://notebooklm.google.com/notebook/${COURSE_CFG.notebook_id}`;
const ADD_SRC_URL  = `${NOTEBOOK_URL}?addSource=true`;

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

console.log(`\n🎓 K-OCR Pipeline — ${COURSE_CFG.course_name}`);
console.log(`   Inbox:    ${COURSE_CFG.local_inbox}`);
console.log(`   OCR out:  ${COURSE_CFG.ocr_output}`);
if (!skipUpload) console.log(`   Notebook: ${NOTEBOOK_URL}`);

// ── Step 1: rclone sync ────────────────────────────────────────────────────────
if (!skipSync) {
  console.log('\n━━ Step 1: Google Drive → Local ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━');
  const remote = `${GLOBAL_CFG.rclone_remote}:${COURSE_CFG.drive_path}`;
  console.log(`   rclone sync ${remote} → ${COURSE_CFG.local_inbox}`);
  mkdirSync(COURSE_CFG.local_inbox, { recursive: true });
  try {
    execSync(
      `rclone sync "${remote}" "${COURSE_CFG.local_inbox}" --progress --transfers=4`,
      { stdio: 'inherit', timeout: 300_000 }
    );
    console.log('✓ Drive sync complete');
  } catch (e) {
    console.log('⚠ rclone sync failed (continuing with local files):', e.message.split('\n')[0]);
  }
} else {
  console.log('\n⏭  Step 1: Drive sync skipped');
}

// ── Step 2: OCR / Convert ──────────────────────────────────────────────────────
mkdirSync(COURSE_CFG.ocr_output, { recursive: true });

if (!skipOcr) {
  console.log('\n━━ Step 2: OCR / Convert to Markdown ━━━━━━━━━━━━━━━━━━━━━━━━━');
  const pythonBin = join(GLOBAL_CFG.venv_bin, 'python');
  const ocrScript = join(__dir, 'ocr_convert.py');
  try {
    execSync(
      `"${pythonBin}" "${ocrScript}" "${COURSE_CFG.local_inbox}" "${COURSE_CFG.ocr_output}"`,
      {
        stdio: 'inherit',
        timeout: 7_200_000,
        env: { ...process.env, VENV_BIN: GLOBAL_CFG.venv_bin },
      }
    );
  } catch (e) {
    console.log('⚠ OCR step had errors (continuing with what was converted)');
  }
} else {
  console.log('\n⏭  Step 2: OCR skipped');
}

if (skipUpload) {
  console.log('\n⏭  Step 3+4: NotebookLM upload skipped (--skip-upload)');
  process.exit(0);
}

// ── Step 3+4: Gist + NotebookLM upload ────────────────────────────────────────
console.log('\n━━ Step 3+4: GitHub Gist + NotebookLM Upload ━━━━━━━━━━━━━━━━━━');

// Load upload log
let uploadedLog = {};
if (existsSync(COURSE_CFG.uploaded_log)) {
  uploadedLog = JSON.parse(readFileSync(COURSE_CFG.uploaded_log, 'utf-8'));
}

// Walk output dir for MD files
function walkMd(dir, base = dir) {
  const result = [];
  try {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) result.push(...walkMd(full, base));
      else if (entry.name.endsWith('.md')) result.push(full);
    }
  } catch (e) {}
  return result;
}

const allMdFiles = walkMd(COURSE_CFG.ocr_output);
const newMdFiles = allMdFiles.filter(f => !uploadedLog[basename(f)]);

if (newMdFiles.length === 0) {
  console.log('✓ Keine neuen MD-Dateien — alles schon hochgeladen.');
  process.exit(0);
}

console.log(`Neue MD-Dateien (${newMdFiles.length}):`);
newMdFiles.forEach(f => console.log(`  • ${basename(f)}`));

// Create GitHub Gist
function createGist(fileName, content) {
  const tmpFile = `/tmp/kocr_gist_${Date.now()}.txt`;
  writeFileSync(tmpFile, content, 'utf-8');
  try {
    const out = execSync(
      `gh gist create "${tmpFile}" --desc "K-OCR ${COURSE_CFG.course_name}: ${fileName}" 2>&1`,
      { maxBuffer: 2 * 1024 * 1024 }
    ).toString().trim();
    const gistLine = out.split('\n').find(l => l.includes('gist.github.com'));
    if (!gistLine) throw new Error('No gist URL in output: ' + out);
    const gistId = gistLine.trim().split('/').pop();
    return `https://gist.githubusercontent.com/${GLOBAL_CFG.gist_github_user}/${gistId}/raw`;
  } finally {
    try { execSync(`rm -f "${tmpFile}"`); } catch (e) {}
  }
}

// Add URL to NotebookLM via ?addSource=true
async function addUrlToNotebook(page, gistUrl, label) {
  console.log(`\n  Adding: ${label}`);
  await page.goto(ADD_SRC_URL, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.locator('.cdk-overlay-backdrop-showing')
    .waitFor({ state: 'visible', timeout: 15000 })
    .catch(() => {});
  await sleep(1500);

  // Click "Websites"
  const websiteBtn = page.locator('button.drop-zone-icon-button')
    .filter({ hasText: /Websites|Website/i }).first();
  if (!await websiteBtn.isVisible({ timeout: 8000 }).catch(() => false)) {
    console.log('  ✗ Websites button not found');
    await page.keyboard.press('Escape');
    return false;
  }
  await websiteBtn.click();
  await sleep(2000);

  // Fill URL in dialog textarea (CDK overlay only, not sidebar)
  const input = page.locator(
    '.cdk-overlay-container textarea, .cdk-overlay-pane textarea, mat-dialog-container textarea'
  ).first();
  if (!await input.isVisible({ timeout: 5000 }).catch(() => false)) {
    console.log('  ✗ URL textarea not found');
    await page.keyboard.press('Escape');
    return false;
  }
  await input.fill(gistUrl);
  await sleep(2000);

  // Click "Einfügen" / "Insert"
  const confirmSels = [
    '.cdk-overlay-container button.mdc-button--unelevated:has-text("Einfügen")',
    '.cdk-overlay-container button:has-text("Einfügen")',
    '.cdk-overlay-pane button:has-text("Einfügen")',
    '.cdk-overlay-container button:has-text("Insert")',
    '.cdk-overlay-pane button:has-text("Insert")',
  ];
  let confirmed = false;
  for (const sel of confirmSels) {
    const el = page.locator(sel).first();
    if (await el.isVisible({ timeout: 1500 }).catch(() => false)) {
      await el.click();
      confirmed = true;
      break;
    }
  }
  if (!confirmed) await page.keyboard.press('Enter');

  await page.locator('.cdk-overlay-backdrop-showing')
    .waitFor({ state: 'hidden', timeout: 20000 })
    .catch(() => {});
  await sleep(4000);
  console.log('  ✓ Submitted');
  return true;
}

// Launch browser
console.log('\nChrome starten...');
const context = await chromium.launchPersistentContext(GLOBAL_CFG.chrome_profile, {
  headless: false,
  channel: 'chrome',
  locale: 'en-US',
  timezoneId: 'Europe/Berlin',
  storageState: GLOBAL_CFG.state_file,
  args: [
    '--disable-blink-features=AutomationControlled',
    '--disable-dev-shm-usage',
    '--no-first-run',
    '--no-default-browser-check',
  ],
});

const page = await context.newPage();
await page.goto('https://notebooklm.google.com/', { waitUntil: 'domcontentloaded', timeout: 30000 });
await sleep(2000);

// Handle account chooser
if (page.url().includes('accounts.google.com')) {
  console.log('Account Chooser — klicke Account...');
  await sleep(1500);
  const items = await page.$$('div[data-identifier], li[data-identifier]');
  for (const item of items) {
    const id = (await item.getAttribute('data-identifier'))?.toLowerCase() || '';
    if (id === GLOBAL_CFG.google_email.toLowerCase()) { await item.click(); break; }
  }
  await page.waitForURL('**/notebooklm.google.com/**', { timeout: 30000 }).catch(() => {});
  await sleep(4000);
}

if (page.url().includes('accounts.google.com')) {
  console.log('\n✗ Nicht eingeloggt!');
  console.log('  Bitte zuerst: DISPLAY=:10 node K-NotebookLM/auth_relogin.mjs');
  await context.close();
  process.exit(1);
}
console.log('✓ Eingeloggt');

// Pre-warm notebook page
await page.goto(NOTEBOOK_URL, { waitUntil: 'domcontentloaded', timeout: 30000 });
await sleep(3000);

// Process files
let uploaded = 0, failed = 0;

for (const mdPath of newMdFiles) {
  const fileName = basename(mdPath);
  console.log(`\n📄 ${fileName}`);

  const content = readFileSync(mdPath, 'utf-8');
  if (content.trim().length < 50) {
    console.log('  ⚠ Inhalt zu kurz — überspringe');
    failed++;
    continue;
  }

  let gistUrl;
  try {
    const header = `# ${fileName}\nKurs: ${COURSE_CFG.course_name}\n\n`;
    gistUrl = createGist(fileName, header + content);
    console.log(`  ✓ Gist: ${gistUrl}`);
  } catch (e) {
    console.log(`  ✗ Gist-Fehler: ${e.message}`);
    failed++;
    continue;
  }

  const ok = await addUrlToNotebook(page, gistUrl, fileName);
  if (ok) {
    uploadedLog[fileName] = { gistUrl, uploadedAt: new Date().toISOString(), sourcePath: mdPath };
    uploaded++;
  } else {
    failed++;
  }
}

// Save log + auth state
writeFileSync(COURSE_CFG.uploaded_log, JSON.stringify(uploadedLog, null, 2));
await context.storageState({ path: GLOBAL_CFG.state_file });
console.log('\n✓ Auth-State gespeichert');
console.log(`\n✅ Fertig — ${uploaded} hochgeladen, ${failed} fehlgeschlagen`);
await context.close();
