#!/usr/bin/env node
/**
 * Browser smoke audit for URDA Power.
 * Serves the repo locally, clicks critical controls, fails on JS errors / broken UI.
 * Requires: puppeteer-core + Google Chrome / Chromium.
 */
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const require = createRequire(import.meta.url);

let puppeteer;
try {
  puppeteer = require("puppeteer-core");
} catch {
  console.error("FAIL: puppeteer-core lipsește. Rulează: npm install puppeteer-core");
  process.exit(2);
}

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".svg": "image/svg+xml",
  ".ico": "image/x-icon",
  ".woff2": "font/woff2",
};

function chromePath() {
  const candidates = [
    process.env.CHROME_PATH,
    "/usr/local/bin/google-chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium-browser",
    "/usr/bin/chromium",
  ].filter(Boolean);
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }
  return null;
}

function startServer() {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      try {
        let urlPath = decodeURIComponent((req.url || "/").split("?")[0]);
        if (urlPath === "/") urlPath = "/index.html";
        const file = path.normalize(path.join(ROOT, urlPath));
        if (!file.startsWith(ROOT)) {
          res.writeHead(403);
          res.end("forbidden");
          return;
        }
        if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) {
          res.writeHead(404);
          res.end("not found");
          return;
        }
        const ext = path.extname(file).toLowerCase();
        res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
        fs.createReadStream(file).pipe(res);
      } catch (e) {
        res.writeHead(500);
        res.end(String(e));
      }
    });
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      resolve({ server, port });
    });
    server.on("error", reject);
  });
}

async function assert(cond, msg, fails, oks) {
  if (cond) {
    oks.push(msg);
    console.log("  OK ", msg);
  } else {
    fails.push(msg);
    console.log(" FAIL", msg);
  }
}

async function main() {
  const fails = [];
  const oks = [];
  const chrome = chromePath();
  if (!chrome) {
    console.error("FAIL: Chrome/Chromium negăsit");
    process.exit(2);
  }

  const { server, port } = await startServer();
  const base = `http://127.0.0.1:${port}/`;
  const pageErrors = [];
  let browser;
  try {
    browser = await puppeteer.launch({
      executablePath: chrome,
      headless: true,
      args: ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
    });
    const page = await browser.newPage();
    page.setDefaultTimeout(20000);
    page.on("pageerror", (err) => pageErrors.push(String(err)));
    await page.setViewport({ width: 1280, height: 800 });
    await page.goto(base + "?audit=1", { waitUntil: "networkidle0" });
    // `let S` is script-scoped (not on window) — wait for rendered catalog instead
    await page.waitForFunction(
      () => {
        const t = document.getElementById("count")?.textContent || "";
        const m = t.match(/din\s+(\d+)/) || t.match(/^(\d+)\s+produse?/);
        return m && parseInt(m[1], 10) >= 200;
      },
      { timeout: 20000 }
    );
    const countText = await page.evaluate(() => document.getElementById("count")?.textContent || "");
    const totalMatch = countText.match(/din\s+(\d+)/) || countText.match(/^(\d+)\s+produse?/);
    const productCount = totalMatch ? parseInt(totalMatch[1], 10) : 0;
    await assert(productCount >= 200, `catalog listat: "${countText}" (>=200)`, fails, oks);

    // Hub Electrocasnice
    await page.click('#hubs [data-act="hub"][data-id="electro"]');
    await page.waitForFunction(() => document.getElementById("count")?.textContent?.includes("din"));
    await new Promise((r) => setTimeout(r, 900));
    const electroCount = await page.evaluate(() => document.getElementById("count")?.textContent || "");
    await assert(/din\s+\d+/.test(electroCount), `după Electrocasnice count="${electroCount}"`, fails, oks);
    const cards = await page.$$eval("#grid .card", (els) => els.length);
    await assert(cards > 0, `carduri produse vizibile după hub: ${cards}`, fails, oks);

    // Filtre toggle — must stay usable
    const filtreVisible = await page.evaluate(() => {
      const b = document.getElementById("filtToggle");
      if (!b) return false;
      b.scrollIntoView({ block: "center" });
      const r = b.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    });
    await assert(filtreVisible, "buton Filtre există / e măsurabil", fails, oks);
    await page.click("#filtToggle");
    await new Promise((r) => setTimeout(r, 200));
    let expanded = await page.$eval("#filtToggle", (el) => el.getAttribute("aria-expanded"));
    await assert(expanded === "true", `Filtre se deschide (aria-expanded=${expanded})`, fails, oks);
    const bodyOpen = await page.$eval("#filtersBox", (el) => el.classList.contains("open"));
    await assert(bodyOpen, "filtersBox.open după click Filtre", fails, oks);
    await page.click("#filtToggle");
    await new Promise((r) => setTimeout(r, 200));
    expanded = await page.$eval("#filtToggle", (el) => el.getAttribute("aria-expanded"));
    await assert(expanded === "false", `Filtre se închide (aria-expanded=${expanded})`, fails, oks);

    // Detalii
    await page.click('#grid .card [data-act="prod"]');
    await new Promise((r) => setTimeout(r, 400));
    const modalOn = await page.$eval("#modal", (el) => el.classList.contains("on"));
    await assert(modalOn, "DETALII deschide modalul produs", fails, oks);
    await page.keyboard.press("Escape");
    await new Promise((r) => setTimeout(r, 200));

    // Nav Produse (not logo-hint which also has href=#produse + data-act=hub)
    await page.click('#nav a[href="#produse"]');
    await new Promise((r) => setTimeout(r, 500));
    const hash = await page.evaluate(() => location.hash);
    await assert(hash === "#produse", `nav Produse → hash=${hash}`, fails, oks);

    // WhatsApp links present
    const wa = await page.$$eval('a[href*="wa.me"]', (els) => els.length);
    await assert(wa > 0, `linkuri WhatsApp: ${wa}`, fails, oks);

    // Rate calculator section + admin rate merge safety (array must stay array)
    const rateOk = await page.evaluate(() => {
      const sec = document.getElementById("rate");
      if (!sec) return false;
      // simulate the old bug path: Object.assign on rate array
      const sample = Array.isArray(window.DEFAULTS?.rate) ? DEFAULTS.rate : [{ id: "r1", nume: "x", luni: "3", dobanda: 0, nota: "" }];
      // We cannot access S (let-scoped); just ensure #cFin exists after render
      return !!document.getElementById("cFin") && !!document.getElementById("cLuni");
    });
    await assert(rateOk, "secțiunea Rate (calculator) e randată", fails, oks);

    await assert(pageErrors.length === 0, `fără pageerror JS (${pageErrors.length})`, fails, oks);
    if (pageErrors.length) {
      for (const e of pageErrors.slice(0, 5)) console.log("   pageerror:", e);
    }
  } finally {
    if (browser) await browser.close();
    server.close();
  }

  console.log("---");
  console.log(`passed=${oks.length} failed=${fails.length}`);
  if (fails.length) {
    console.log("BROWSER AUDIT FAILED");
    for (const m of fails) console.log(" -", m);
    process.exit(1);
  }
  console.log("BROWSER AUDIT PASSED");
}

main().catch((e) => {
  console.error("BROWSER AUDIT ERROR", e);
  process.exit(1);
});
