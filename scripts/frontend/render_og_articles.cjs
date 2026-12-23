// Photograph the article cards (scripts/frontend/og_article.py) in one local
// headless Chromium: every <name>.html of a directory becomes <name>.png
// beside it.  As in render_og_card.cjs, every request that is not a card's own
// file is aborted and counted, and og_card.run_renderer refuses a render that
// attempted any.  `overflow` names each card where a line of the heading is
// wider than its column, the heading reaches the foot line, or a part of the
// drawing leaves the drawing's box.  Run from frontend/ so @playwright/test
// resolves to the pinned version in package-lock.json.
// Usage: node render_og_articles.cjs <directory> <width> <height>
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(require.resolve("@playwright/test", { paths: [process.cwd()] }));

function misplaced() {
  const box = (selector) => document.querySelector(selector).getBoundingClientRect();
  const column = box(".tx"), foot = box(".ft"), found = [];
  for (const line of document.querySelectorAll(".tx span")) {
    if (line.getBoundingClientRect().right > column.right + 0.5) found.push(line.textContent);
  }
  if (column.bottom > foot.top - 12) found.push("heading height");
  const drawing = document.querySelector(".pl svg");
  if (drawing) {
    const bounds = drawing.getBoundingClientRect();
    for (const part of drawing.querySelectorAll("text, line, path, circle, rect, use")) {
      if (part.closest("defs") || !part.getClientRects().length) continue;
      const own = part.getBoundingClientRect();
      if (own.left < bounds.left || own.right > bounds.right || own.top < bounds.top || own.bottom > bounds.bottom) {
        found.push(`drawing ${part.tagName} ${part.getAttribute("class")}`);
      }
    }
  }
  return found;
}

(async () => {
  const [directory, width, height] = process.argv.slice(2);
  const size = { width: Number(width), height: Number(height) };
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: size, deviceScaleFactor: 1 });
  let external = 0;
  await page.route("**/*", (route) => {
    if (route.request().url().startsWith("file://")) return route.continue();
    external += 1;
    return route.abort();
  });
  const overflow = {};
  for (const name of fs.readdirSync(directory).filter((entry) => entry.endsWith(".html")).sort()) {
    const card = path.basename(name, ".html");
    await page.goto("file://" + path.join(directory, name), { waitUntil: "load" });
    const found = await page.evaluate(misplaced);
    if (found.length) overflow[card] = found;
    await page.screenshot({ path: path.join(directory, `${card}.png`), clip: { x: 0, y: 0, ...size } });
  }
  const renderer = `chromium ${browser.version()} ${process.platform}`;
  await browser.close();
  console.log(JSON.stringify({ external_requests: external, overflow, renderer }));
})().catch((error) => {
  console.error(String(error && error.stack || error));
  process.exit(1);
});
