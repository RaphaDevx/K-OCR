#!/usr/bin/env node
/**
 * K-OCR — Create a new NotebookLM notebook
 *
 * Navigates to NotebookLM home, clicks "New notebook",
 * waits for the URL to contain the new notebook ID, then
 * saves the ID into the course config JSON.
 *
 * Usage:
 *   DISPLAY=:10 node K-OCR/create_notebook.mjs --name "Tourismus KuSo" --course tourismus
 */

import pkg from '/home/raphael/.npm/_npx/16baa19dd5d31de6/node_modules/patchright/index.js';
const { chromium } = pkg;
import { readFileSync, writeFileSync } from 'fs';
import { join, dirname } from 'path';
import { fileURLToPath } from 'url';

const __dir = dirname(fileURLToPath(import.meta.url));
const GLOBAL_CFG = JSON.parse(readFileSync(join(__dir, 'config.json'), 'utf-8'));

const args = process.argv.slice(2);
const nameIdx = args.indexOf('--name');
const courseIdx = args.indexOf('--course');
const notebookName = nameIdx !== -1 ? args[nameIdx + 1] : 'New Notebook';
const courseFile = courseIdx !== -1 ? join(__dir, 'courses', `${args[courseIdx + 1]}.json`) : null;

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

console.log(`Erstelle Notebook: "${notebookName}"...`);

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
await sleep(3000);

if (page.url().includes('accounts.google.com')) {
  console.log('✗ Nicht eingeloggt! Bitte zuerst ausführen:');
  console.log('  DISPLAY=:10 node K-NotebookLM/auth_relogin.mjs');
  await context.close();
  process.exit(1);
}

console.log('✓ Eingeloggt — suche "New Notebook" Button...');

// Try several selectors for the "New notebook" button/card
const newBtnSels = [
  'button:has-text("Neu erstellen")',
  'button:has-text("New notebook")',
  'button:has-text("Neues Notebook")',
  '[aria-label*="Neu"]',
  '[aria-label*="New"]',
  // The card with "+" and "Neues Notebook erstellen" text
  '.notebook-create-card',
  'mat-card:has-text("Neues Notebook erstellen")',
  'mat-card:has-text("New notebook")',
  // Generic click on any element with create text
  '*:has-text("Neues Notebook erstellen") >> visible=true',
];

let clicked = false;
for (const sel of newBtnSels) {
  try {
    const el = page.locator(sel).first();
    if (await el.isVisible({ timeout: 2000 }).catch(() => false)) {
      await el.click();
      clicked = true;
      console.log(`  ✓ Clicked: ${sel}`);
      break;
    }
  } catch (e) {}
}

if (!clicked) {
  // Fallback: click the "+" button icon or any clickable element with "Neu erstellen"
  console.log('  Trying fallback: click "+" create element...');
  try {
    await page.getByText('Neues Notebook erstellen').click({ timeout: 5000 });
    clicked = true;
    console.log('  ✓ Clicked via getByText');
  } catch (e) {}
}

if (!clicked) {
  await page.screenshot({ path: '/tmp/create_notebook_debug.png', fullPage: true });
  console.log('  ✗ Could not find "New notebook" button');
  console.log('  Screenshot saved to /tmp/create_notebook_debug.png');
  await context.close();
  process.exit(1);
}

// Wait for URL to change to /notebook/...
console.log('Warte auf Notebook-Erstellung...');
await page.waitForURL('**/notebook/**', { timeout: 20000 }).catch(() => {});
await sleep(2000);

const finalUrl = page.url();
const match = finalUrl.match(/notebook\/([a-f0-9-]+)/);
if (!match) {
  console.log('✗ Notebook-ID nicht in URL gefunden:', finalUrl);
  await context.close();
  process.exit(1);
}

const notebookId = match[1];
console.log(`\n✅ Notebook erstellt!`);
console.log(`   ID:  ${notebookId}`);
console.log(`   URL: https://notebooklm.google.com/notebook/${notebookId}`);

if (courseFile) {
  const cfg = JSON.parse(readFileSync(courseFile, 'utf-8'));
  cfg.notebook_id = notebookId;
  cfg.notebook_name = notebookName;
  writeFileSync(courseFile, JSON.stringify(cfg, null, 2));
  console.log(`   → ${courseFile} aktualisiert`);
}

await context.storageState({ path: GLOBAL_CFG.state_file });
await context.close();
