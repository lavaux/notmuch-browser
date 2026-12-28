// Render the PNG icons in web/icons/ from the two SVG sources. Run after editing either SVG.
// favicon.svg is drawn on a 16px grid for browser tabs, icon.svg is the full drawing.
import { readFile } from "node:fs/promises";
import { chromium } from "playwright";

const dir = new URL("../web/icons/", import.meta.url);
const OUTPUTS = [
  { source: "favicon.svg", size: 16 },
  { source: "favicon.svg", size: 32 },
  { source: "favicon.svg", size: 48 },
  { source: "icon.svg", size: 192 },
  { source: "icon.svg", size: 512 },
  // iOS rounds the corners itself and paints transparent ones black, so this one is a full square.
  { source: "icon.svg", size: 180, name: "apple-touch-icon.png", background: "#1b57c7" },
];

const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  for (const { source, size, name = `icon-${size}.png`, background = "transparent" } of OUTPUTS) {
    const svg = await readFile(new URL(source, dir), "base64");
    await page.setViewportSize({ width: size, height: size });
    await page.setContent(
      `<body style="margin:0;background:${background}">` +
        `<img style="display:block" width="${size}" height="${size}" src="data:image/svg+xml;base64,${svg}">`,
    );
    await page.screenshot({ path: new URL(name, dir).pathname, omitBackground: true });
    console.log(`${name} (${size}px from ${source})`);
  }
} finally {
  await browser.close();
}
