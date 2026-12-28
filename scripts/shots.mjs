// Drives the real UI against a fixture store. Asserts behaviour, then captures screenshots.
//   node scripts/shots.mjs /tmp/nb-fixture [outdir]
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const fixture = process.argv[2];
const out = process.argv[3] || "shots";
if (!fixture) {
  console.error("usage: node scripts/shots.mjs <fixture directory> [outdir]");
  process.exit(2);
}
mkdirSync(out, { recursive: true });
mkdirSync(fixture, { recursive: true });
const PORT = Number(process.env.SHOTS_PORT || 8799);
const BASE = `http://127.0.0.1:${PORT}`;
let failures = 0;
// Reduced motion leaves a 0.01ms transition on everything, so wait a moment before capturing.
const shot = async (page, path) => {
  await page.waitForTimeout(300);
  await page.screenshot({ path });
};
const check = (name, ok, extra = "") => {
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${extra ? "  " + extra : ""}`);
  if (!ok) failures += 1;
};

// A fixture labels file, so the run never reads the real ~/.local/share/slack-archive one
const labels = join(fixture, "slack-labels.json");
writeFileSync(labels, JSON.stringify({ version: 1, labels: { "slack/acme/d0dm": "Zo\u00e9 Fixture", "slack/acme/mpdm-carol--me--zoe-1": "Carol Example; Zo\u00e9 Fixture; \u2026" } }));
const server = spawn(".venv/bin/python", ["scripts/fixture_db.py", fixture, "--run", "--slack-labels", labels, "--no-browser", "--port", String(PORT)], {
  stdio: ["ignore", "pipe", "inherit"],
});
// However this script ends: the server holds a scratch daemon of its own.
process.on("exit", () => server.kill());
await new Promise((resolve, reject) => {
  // Cleared once the server is up: left running, it killed the server 15 s into the checks.
  const timer = setTimeout(() => reject(new Error("server did not start")), 15000);
  server.stdout.on("data", (d) => {
    if (String(d).includes("serving on")) {
      clearTimeout(timer);
      resolve();
    }
  });
  server.on("exit", (c) => reject(new Error(`server exited ${c}`)));
});

const browser = await chromium.launch();
const consoleErrors = [];

// `wait` names what shows once the page has loaded: a list row, a state box, or, in the
// Slack stream, a message.
async function open({ width, height, scheme = "light", hash = "", wait = ".thread, .state-box, .stream-item" }) {
  const context = await browser.newContext({ viewport: { width, height }, colorScheme: scheme, reducedMotion: "reduce" });
  const page = await context.newPage();
  page.on("console", (m) => m.type() === "error" && consoleErrors.push(`${m.text()} @ ${page.url()}`));
  page.on("pageerror", (e) => consoleErrors.push(`pageerror: ${e.message}`));
  await page.goto(`${BASE}/${hash}`);
  await page.waitForSelector(wait, { timeout: 10000 });
  return { context, page };
}

const threadIdOf = async (mid) => {
  const q = encodeURIComponent(`id:"${mid}"`);
  const res = await fetch(`${BASE}/api/search?q=${q}`);
  return (await res.json()).threads[0].thread;
};
const tagsOfThread = async (tid) => {
  const data = await (await fetch(`${BASE}/api/thread/${tid}`)).json();
  return Object.fromEntries(data.messages.map((m) => [m.id, [...m.tags].sort()]));
};

try {
  // ------------------------------------------------------------ behaviour
  {
    const { context, page } = await open({ width: 1440, height: 900, hash: "#q=*" });
    check("list renders threads", (await page.locator(".thread").count()) === 9);
    check("All mail shows an empty search field and a plain title", (await page.locator("#search").inputValue()) === "" && (await page.locator(".list .list-title").innerText()) === "All mail");
    check("unread rows are marked", (await page.locator(".thread.is-unread").count()) > 0);
    // Top bar layout: no stray menu button on desktop, search centred in the 56px bar.
    check("the menu button is hidden on desktop", !(await page.locator(".menu-button").isVisible()));
    const bar = await page.locator(".topbar").boundingBox();
    const box = await page.locator(".search").boundingBox();
    const offset = Math.abs(box.y + box.height / 2 - (bar.y + bar.height / 2));
    check("search field is vertically centred in the top bar", offset <= 1.5, `offset=${offset.toFixed(1)}px bar=${bar.height}px`);

    // Inline image and link inside the sandboxed HTML frame.
    const cidTid = await threadIdOf("cid@test");
    await page.goto(`${BASE}/#q=*&t=${cidTid}`);
    await page.waitForSelector(".mail-frame, .text");
    const frameEl = page.locator("iframe.mail-frame");
    if ((await frameEl.count()) === 0) await page.getByRole("button", { name: "Show HTML version" }).click();
    const frame = page.frameLocator("iframe.mail-frame");
    await frame.locator("img").first().waitFor();
    const natural = await frame.locator("img").first().evaluate((img) => new Promise((r) => (img.complete ? r(img.naturalWidth) : img.addEventListener("load", () => r(img.naturalWidth)))));
    check("cid image loads inside the sandboxed frame", natural > 0, `naturalWidth=${natural}`);
    check("no remote image survives", (await frame.locator('img[src*="evil"]').count()) === 0);
    await shot(page, `${out}/desktop-light-htmlmail.png`);

    const hostileTid = await threadIdOf("hostile@test");
    await page.goto(`${BASE}/#q=*&t=${hostileTid}`);
    await page.waitForSelector("iframe.mail-frame");
    const popupPromise = context.waitForEvent("page", { timeout: 5000 }).catch(() => null);
    await page.frameLocator("iframe.mail-frame").getByRole("link", { name: "good link" }).click();
    const popup = await popupPromise;
    check("a link in HTML mail opens a new page", popup !== null);
    if (popup) await popup.close();
    check("script and javascript: links are gone from the frame", (await page.frameLocator("iframe.mail-frame").locator("script, a[href^=javascript]").count()) === 0);

    // Flag then undo on the partly flagged thread, checked per message.
    const mixedTid = await threadIdOf("mixed0@test");
    const before = await tagsOfThread(mixedTid);
    await page.goto(`${BASE}/#q=*&t=${mixedTid}`);
    await page.waitForSelector(".reader-subject");
    await page.getByRole("button", { name: /^Flag$|^Flagged$/ }).waitFor();
    // thread already holds a flagged message, so the button reads Flagged: unflag then undo.
    await page.keyboard.press("f");
    await page.getByText("Thread unflagged").waitFor();
    const during = await tagsOfThread(mixedTid);
    check("unflag removed flagged from every message", Object.values(during).every((t) => !t.includes("flagged")));
    await page.getByRole("button", { name: "Undo" }).click();
    await page.getByText(/^Undone: /).waitFor();
    const after = await tagsOfThread(mixedTid);
    check("undo restores the exact per-message tags", JSON.stringify(after) === JSON.stringify(before), JSON.stringify({ before, after }));

    // Collapsed messages carry a chevron and expand on click.
    const collapsed = page.locator(".message.is-collapsed").first();
    check("collapsed messages show a chevron", (await collapsed.locator(".message-chevron svg").count()) === 1);
    await collapsed.locator(".message-toggle").click();
    check("a collapsed message expands on click", (await page.locator(".message.is-collapsed").count()) === 1);

    // Tag editor.
    await page.keyboard.press("t");
    await page.locator(".tag-input").fill("project-x");
    await page.keyboard.press("Enter");
    await page.getByText("Added tag project-x").waitFor();
    check("a typed tag is added", (await page.locator(".chip-name", { hasText: "project-x" }).count()) === 1);
    await page.getByRole("button", { name: "Undo" }).click();
    await page.getByText(/^Undone: /).waitFor();
    check("undo removes the added tag", (await page.locator(".chip-name", { hasText: "project-x" }).count()) === 0);
    await page.locator(".tag-input").fill("-bad tag");
    await page.keyboard.press("Enter");
    check("an invalid tag name is refused inline", await page.locator(".tag-error").isVisible());

    // Keyboard navigation and search.
    await page.keyboard.press("Escape");
    await page.locator("body").click({ position: { x: 700, y: 10 } });
    await page.keyboard.press("/");
    check("/ focuses the search field", await page.locator("#search").evaluate((el) => el === document.activeElement));
    await page.locator("#search").fill("subject:attachment");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.querySelectorAll(".thread").length === 1);
    check("search narrows the list", (await page.locator(".thread").count()) === 1);
    // Colour roles: tag pills carry a hue, matching words are highlighted, senders get avatars.
    await page.goto(`${BASE}/#q=${encodeURIComponent("thread tag:inbox")}`);
    await page.waitForSelector(".thread");
    check("search terms are highlighted in the list", (await page.locator(".thread-subject mark.hit").count()) > 0 && (await page.locator(".thread-subject mark.hit").first().innerText()).toLowerCase() === "thread");
    check("a tag in a query is not highlighted as text", (await page.locator("mark.hit", { hasText: /^inbox$/i }).count()) === 0);
    check("user tags show as hued pills in the list", (await page.locator(".tag-pill[data-hue]").count()) > 0);
    check("system tags are not shown as pills in the list", (await page.locator(".tag-pill", { hasText: /^(inbox|unread)$/ }).count()) === 0);
    await page.locator(".thread").first().click();
    await page.waitForSelector(".avatar");
    check("messages show a sender avatar", (await page.locator(".avatar[data-hue]").count()) > 0);
    check("hit words are highlighted in the message body", (await page.locator(".text mark.hit, .reader-subject mark.hit").count()) > 0);
    await page.locator("#search").fill("foo AND (");
    await page.keyboard.press("Enter");
    await page.waitForSelector(".state-box[role=alert]");
    check("a bad query shows an inline error with retry", await page.getByRole("button", { name: "Try again" }).isVisible());
    // The browser logs the deliberate 400 as a console error. Expected, so drop it.
    for (let i = consoleErrors.length - 1; i >= 0; i--) if (consoleErrors[i].includes("status of 400")) consoleErrors.splice(i, 1);
    await context.close();
  }

  // The About dialog, and the keys that must not reach the mail behind it.
  {
    const { context, page } = await open({ width: 1440, height: 900, hash: `#q=*&t=${await threadIdOf("mixed0@test")}` });
    await page.waitForSelector(".reader-subject");
    check("the brand shows the app icon", await page.locator(".brand-mark").evaluate((img) => img.complete && img.naturalWidth > 0));
    const button = page.getByRole("button", { name: "About notmuch-browser" });
    const last = await button.boundingBox();
    check("the About button ends the top bar", Math.abs(last.x + last.width - (1440 - 16)) <= 1, `right=${last.x + last.width}`);
    const dialog = page.getByRole("dialog", { name: "notmuch-browser" });
    await button.click();
    const about = await (await fetch(`${BASE}/api/about`)).json();
    await dialog.getByText(`Version ${about.version}`, { exact: true }).waitFor();
    check("About names the server and library versions", await dialog.getByText(`mailpack ${about.mailpack}`, { exact: true }).isVisible(), JSON.stringify(about));
    let writes = 0;
    page.on("request", (request) => request.method() === "POST" && (writes += 1));
    const hashBefore = await page.evaluate(() => location.hash);
    for (const key of ["f", "u", "z", "j"]) await page.keyboard.press(key);
    await page.waitForTimeout(300);
    check("mail keys do nothing behind the dialog", writes === 0 && (await page.evaluate(() => location.hash)) === hashBefore, `writes=${writes}`);
    await page.keyboard.press("Escape");
    check("Escape closes About and returns the focus", !(await dialog.isVisible()) && (await button.evaluate((b) => b === document.activeElement)));
    await button.click();
    await dialog.getByText("Search, read and tag").click();
    check("a click inside keeps About open", await dialog.isVisible());
    await page.mouse.click(20, 880);
    check("a click on the backdrop closes About", !(await dialog.isVisible()));
    await page.route("**/api/about", (route) => route.fulfill({ status: 503, json: { error: "Not now.", kind: "busy" } }));
    await page.reload();
    await page.getByRole("button", { name: "About notmuch-browser" }).click();
    check("About says when the version cannot be read", await dialog.getByText("Not now.").waitFor().then(() => true, () => false));
    for (let i = consoleErrors.length - 1; i >= 0; i--) if (consoleErrors[i].includes("status of 503")) consoleErrors.splice(i, 1);
    await context.close();
  }
  for (const scheme of ["light", "dark"]) {
    const { context, page } = await open({ width: 1440, height: 900, scheme, hash: "#q=*" });
    await page.getByRole("button", { name: "About notmuch-browser" }).click();
    await page.getByText(/^Version /).waitFor();
    await shot(page, `${out}/desktop-${scheme}-about.png`);
    await context.close();
    const phone = await open({ width: 390, height: 844, scheme, hash: "#q=*" });
    await phone.page.getByRole("button", { name: "Show tags" }).click();
    await phone.page.waitForSelector(".rail-heading");
    await shot(phone.page, `${out}/mobile-${scheme}-drawer.png`);
    await phone.page.locator(".rail-about").click();
    await phone.page.getByText(/^Version /).waitFor();
    const box = await phone.page.locator(".about").boundingBox();
    check(`About fits a phone (${scheme})`, box.x >= 8 && box.x + box.width <= 382, JSON.stringify(box));
    await shot(phone.page, `${out}/mobile-${scheme}-about.png`);
    await phone.context.close();
  }

  // Light override on a dark system preference holds.
  {
    const { context, page } = await open({ width: 1440, height: 900, scheme: "dark", hash: "#q=*" });
    check("dark system starts dark", (await page.evaluate(() => document.documentElement.dataset.theme)) === "dark");
    await page.getByRole("button", { name: "Switch to light theme" }).click();
    // The reduced-motion reset leaves a 0.01ms transition, so give the style one frame to settle.
    await page.waitForFunction(() => getComputedStyle(document.body).backgroundColor === "rgb(243, 245, 248)", null, { timeout: 2000 }).catch(() => {});
    const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const themeNow = await page.evaluate(() => document.documentElement.dataset.theme);
    check("manual light choice holds on a dark system", themeNow === "light" && bg === "rgb(243, 245, 248)", `theme=${themeNow} bg=${bg}`);
    await page.reload();
    await page.waitForSelector(".thread");
    check("the choice survives a reload", (await page.evaluate(() => document.documentElement.dataset.theme)) === "light");
    await context.close();
  }

  // ----------------------------------------------------------- Slack mode
  {
    const { context, page } = await open({ width: 1440, height: 900, hash: "#q=*" });
    check("the Mail mode does not load the emoji table", !(await page.evaluate(() => performance.getEntriesByType("resource").some((e) => /\/assets\/emoji\./.test(e.name)))));
    check("Mail mode All mail shows no Slack thread", (await page.locator(".thread", { hasText: /Weekly telecon|Lunch tomorrow/ }).count()) === 0);
    check("Mail mode hides the Slack tags in the rail", (await page.locator(".rail-item", { hasText: /^slack/ }).count()) === 0);
    await page.getByRole("button", { name: "Slack", exact: true }).click();
    await page.waitForFunction(() => document.querySelectorAll(".stream-item").length > 0, null, { timeout: 5000 }).catch(() => {});
    check("All mail to Slack opens the stream", (await page.locator(".stream-item").count()) > 0 && !page.url().includes("v="));
    check("the emoji table loads with the Slack mode", await page.evaluate(() => performance.getEntriesByType("resource").some((e) => /\/assets\/emoji\./.test(e.name))));
    await page.locator(".stream .view-switch a", { hasText: "List" }).click();
    await page.waitForFunction(() => document.querySelector(".list .list-title")?.textContent === "All Slack" && document.querySelectorAll(".thread").length > 0, null, { timeout: 5000 }).catch(() => {});
    const slackRows = await page.locator(".thread").count();
    check("the Slack list shows only the Slack threads", slackRows === 50 && (await page.locator(".thread", { hasText: "Weekly telecon" }).count()) === 1 && (await page.locator(".thread", { hasText: /Plain greeting|Long thread/ }).count()) === 0, `rows=${slackRows}`);
    check("a Slack subject shows its emoji in the list", (await page.locator(".thread", { hasText: "Coffee machine fixed" }).locator(".thread-subject .emoji").innerText().catch(() => "")) === "\u2615");
    check("a Slack row shows its channel as one #pill", (await page.locator(".thread .tag-pill", { hasText: "#general" }).count()) === 2 && (await page.locator(".thread .tag-pill", { hasText: /^slack/ }).count()) === 0);
    check("the URL carries the Slack mode", page.url().includes("m=slack"));
    check("the search field speaks of Slack", ((await page.locator("#search").getAttribute("placeholder")) || "").startsWith("Search Slack"));
    check("the Slack switch is pressed", (await page.getByRole("button", { name: "Slack", exact: true }).getAttribute("aria-pressed")) === "true");
    check("channels are grouped under their workspace", (await page.locator(".rail-heading", { hasText: /^acme$/ }).count()) === 1 && (await page.locator(".rail-item", { hasText: /^general/ }).count()) === 1 && (await page.locator(".rail-item", { hasText: /^Zoé Fixture/ }).count()) === 1);
    check("a group DM shows its people, with the full list on hover", (await page.locator(".rail-item", { hasText: /^mpdm-/ }).count()) === 0 && (await page.locator('.rail-label[title="Carol Example; Zo\u00e9 Fixture; \u2026"]').count()) === 1);
    check("a named DM shows its person, not its id", (await page.locator(".rail-item", { hasText: /^d0dm/ }).count()) === 0 && (await page.locator(".thread .tag-pill", { hasText: "#d0dm" }).count()) === 0);
    await page.locator(".rail-item", { hasText: /^general/ }).locator(".rail-count").waitFor({ timeout: 10000 }).catch(() => {});
    check("a channel shows its unread thread count", (await page.locator(".rail-item", { hasText: /^general/ }).locator(".rail-count").innerText().catch(() => "")) === "1");
    await page.locator(".rail-item", { hasText: /^Unread/ }).locator(".rail-count").waitFor({ timeout: 10000 }).catch(() => {});
    check("Slack Unread counts Slack threads only", (await page.locator(".rail-item", { hasText: /^Unread/ }).locator(".rail-count").innerText().catch(() => "")) === "2");
    check("a channel link keeps the mode", ((await page.locator(".rail-item", { hasText: /^general/ }).getAttribute("href")) || "").includes("m=slack"));
    await page.locator(".thread", { hasText: "Weekly telecon" }).click();
    await page.waitForSelector(".reader[data-source=slack] .inline-image");
    const width = await page.locator(".inline-image").first().evaluate((img) => new Promise((r) => (img.complete ? r(img.naturalWidth) : img.addEventListener("load", () => r(img.naturalWidth)))));
    check("a Slack image shows inline in the reader", width > 0, `naturalWidth=${width}`);
    check("a Slack image is not put in the HTML frame", (await page.locator("iframe.mail-frame").count()) === 0);
    await shot(page, `${out}/desktop-light-slack.png`);
    await page.reload();
    await page.waitForSelector(".thread");
    check("the Slack mode and the list view survive a reload", (await page.locator(".list .list-title").innerText()) === "All Slack" && page.url().includes("v=list"));
    await page.getByRole("button", { name: "Mail", exact: true }).click();
    await page.waitForFunction(() => document.querySelector(".list .list-title")?.textContent === "All mail" || document.querySelector(".list .list-query")?.textContent === "tag:inbox", null, { timeout: 5000 }).catch(() => {});
    await page.goto(`${BASE}/#q=*`);
    await page.waitForFunction(() => document.querySelector(".list .list-title")?.textContent === "All mail" && document.querySelectorAll(".thread").length > 0, null, { timeout: 5000 }).catch(() => {});
    check("back in Mail, All mail has its 9 threads", (await page.locator(".thread").count()) === 9);
    await context.close();
  }
  {
    const { context, page } = await open({ width: 1440, height: 900, scheme: "dark", hash: "#m=slack&v=list&q=*" });
    await page.locator(".thread", { hasText: "Weekly telecon" }).click();
    await page.waitForSelector(".inline-image");
    await shot(page, `${out}/desktop-dark-slack.png`);
    await context.close();
    const phone = await open({ width: 390, height: 844, hash: "#m=slack&v=list&q=*" });
    check("the mode switch fits on a phone", await phone.page.locator(".topbar .mode-switch").isVisible());
    const slackFit = await phone.page.locator("#search").evaluate((input) => {
      const style = getComputedStyle(input);
      const ctx = document.createElement("canvas").getContext("2d");
      ctx.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      return ctx.measureText(input.placeholder).width <= input.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    });
    check("the phone placeholder fits in Slack mode", slackFit);
    await shot(phone.page, `${out}/mobile-light-slack-list.png`);
    await phone.context.close();
  }

  // -------------------------------------------------------- Slack stream
  {
    const GENERAL = `#m=slack&q=${encodeURIComponent("tag:slack/acme/general")}`;
    const { context, page } = await open({ width: 1440, height: 900, hash: GENERAL, wait: ".stream-item" });
    check("a Slack channel opens as a stream, not the panes", (await page.locator(".stream").isVisible()) && !(await page.locator(".list").isVisible()) && !page.url().includes("v="));
    const times = await page.locator(".stream-item").evaluateAll((els) => els.map((el) => Number(el.dataset.timestamp)));
    check("stream messages run oldest to newest", times.length === 2 && times[0] < times[1], JSON.stringify(times));
    const root = page.locator(".stream-item", { hasText: "Notes from the weekly telecon" });
    const lone = page.locator(".stream-item", { hasText: "coffee machine" });
    check("only a message with replies has a replies button", (await root.locator(".stream-replies").count()) === 1 && (await lone.locator(".stream-replies").count()) === 0);
    const emoji = async (label) => lone.locator(`.emoji[aria-label="${label}"]`).innerText().catch(() => "");
    check("a Slack shortcode shows as its emoji", (await emoji("coffee")) === "\u2615", await emoji("coffee"));
    check("a skin tone applies to its emoji", (await emoji("+1")) === "\u{1F44D}\u{1F3FC}", await emoji("+1"));
    check("a workspace's own emoji shows as a quiet :name: chip", (await lone.locator(".emoji-custom").innerText().catch(() => "")) === ":zoom:");
    const loneText = await lone.locator(".message-body").innerText();
    check("text that only looks like a shortcode stays as written", loneText.includes("10:30:45") && (await lone.locator(".emoji, .emoji-custom").count()) === 3, loneText);
    check("a link with colons stays one whole link", (await lone.locator('a[href="https://example.org/a:b:c"]').count()) === 1);
    await root.locator(".stream-replies").click();
    await page.waitForFunction(() => document.querySelectorAll(".stream-reply").length === 2, null, { timeout: 5000 }).catch(() => {});
    check("clicking the replies unfolds them in place", (await root.locator(".stream-reply").count()) === 2 && (await root.locator(".stream-reply", { hasText: "Late to the party" }).isVisible()) && (await root.locator(".stream-replies").getAttribute("aria-expanded")) === "true");
    check("the root keeps its inline image in the stream", (await root.locator(".inline-image").count()) === 1 && (await page.locator("iframe").count()) === 0);
    check("a single channel shows no #channel label", (await page.locator(".stream-channel").first().isVisible()) === false);
    await shot(page, `${out}/desktop-light-slack-stream.png`);
    await root.locator(".stream-replies").click();
    await page.waitForFunction(() => !document.querySelector(".stream-reply")?.checkVisibility(), null, { timeout: 5000 }).catch(() => {});
    check("a second click folds the replies", !(await root.locator(".stream-reply").first().isVisible()) && (await root.locator(".stream-replies").getAttribute("aria-expanded")) === "false");

    await root.hover();
    await root.locator(".stream-open").click();
    await page.waitForSelector(".reader .message", { timeout: 5000 }).catch(() => {});
    check("Open thread shows the reader for that thread", page.url().includes("t=") && (await page.locator(".reader").isVisible()) && (await page.locator(".reader", { hasText: "Weekly telecon" }).count()) === 1);
    await page.locator(".rail-item", { hasText: /^random/ }).click();
    await page.waitForSelector(".stream-item", { timeout: 5000 }).catch(() => {});
    check("after Open thread, a rail link comes back to the stream", (await page.locator(".stream").isVisible()) && !page.url().includes("v=list"));

    await page.goto(`${BASE}/#m=slack&q=*`);
    await page.waitForFunction(() => document.querySelectorAll(".stream-item").length >= 50, null, { timeout: 5000 }).catch(() => {});
    const view = await page.locator(".stream-body").evaluate((b) => {
      const last = [...b.querySelectorAll(".stream-item")].pop().getBoundingClientRect();
      const box = b.getBoundingClientRect();
      return { top: b.scrollTop, inside: last.bottom <= box.bottom + 1 && last.bottom > box.top, items: b.querySelectorAll(".stream-item").length };
    });
    check("All Slack opens scrolled to the newest message", view.items === 50 && view.top > 0 && view.inside, JSON.stringify(view));
    check("All Slack labels each message with its #channel", (await page.locator(".stream-item", { hasText: "Lunch tomorrow" }).locator(".stream-channel", { hasText: "#d0dm" }).isVisible()) && (await page.locator(".stream-channel", { hasText: "#random" }).first().isVisible()));
    check("the Slack stream shows no mail", (await page.locator(".stream-item", { hasText: /Plain greeting|Long thread|Mixed tags/ }).count()) === 0);
    // Scroll to just below the top so native scroll anchoring would show if it were active.
    await page.locator(".stream-body").evaluate((b) => { b.scrollTop = 4; });
    const anchor = page.locator(".stream-item").first();
    const anchorId = await anchor.getAttribute("data-thread");
    const before = (await anchor.boundingBox()).y;
    await page.getByRole("button", { name: "Show older messages" }).click();
    await page.waitForFunction(() => document.querySelectorAll(".stream-item").length > 50, null, { timeout: 5000 }).catch(() => {});
    const ids = await page.locator(".stream-item").evaluateAll((els) => els.map((el) => el.dataset.thread));
    const after = (await page.locator(`.stream-item[data-thread="${anchorId}"]`).boundingBox()).y;
    check("Show older messages adds the older ones once", ids.length === 59 && new Set(ids).size === ids.length && (await page.getByRole("button", { name: "Show older messages" }).count()) === 0, `n=${ids.length}`);
    check("loading older messages keeps the view on the same message", Math.abs(after - before) <= 4, `before=${before} after=${after}`);
    check("the Slack mode has the List | Stream switch", await page.locator(".stream .view-switch").isVisible());
    await page.locator(".stream .view-switch a", { hasText: "List" }).click();
    await page.waitForSelector(".thread");
    check("the switch shows the list and writes v=list", page.url().includes("v=list") && (await page.locator(".list").isVisible()) && !(await page.locator(".stream").isVisible()));
    await page.locator(".rail-item", { hasText: /^general/ }).click();
    await page.waitForFunction(() => document.querySelector(".list .list-query")?.textContent.includes("general") && document.querySelectorAll(".list .thread").length === 2, null, { timeout: 5000 }).catch(() => {});
    check("in the list view a rail link keeps the list", page.url().includes("v=list") && (await page.locator(".thread").count()) === 2);
    await page.locator(".list .view-switch a", { hasText: "Stream" }).click();
    await page.waitForSelector(".stream-item", { timeout: 5000 }).catch(() => {});
    check("Stream comes back from the list", (await page.locator(".stream").isVisible()) && !page.url().includes("v="));
    await page.getByRole("button", { name: "Mail", exact: true }).click();
    await page.waitForSelector(".thread");
    check("the Mail mode has no view switch", (await page.locator(".list .view-switch").count()) === 0 && (await page.locator(".view-switch").first().isVisible()) === false && (await page.locator(".stream").isVisible()) === false);
    await context.close();
  }
  {
    const GENERAL = `#m=slack&q=${encodeURIComponent("tag:slack/acme/general")}`;
    const { context, page } = await open({ width: 1440, height: 900, scheme: "dark", hash: GENERAL, wait: ".stream-item" });
    await page.locator(".stream-replies").first().click();
    await page.waitForSelector(".stream-reply");
    await shot(page, `${out}/desktop-dark-slack-stream.png`);
    await context.close();
    const phone = await open({ width: 390, height: 844, hash: GENERAL, wait: ".stream-item" });
    await phone.page.locator(".stream-replies").first().click();
    await phone.page.waitForSelector(".stream-reply");
    const width = await phone.page.evaluate(() => document.documentElement.scrollWidth);
    check("the stream fits a phone without sideways scroll", width <= 390, `scrollWidth=${width}`);
    await shot(phone.page, `${out}/mobile-light-slack-stream.png`);
    await phone.context.close();
  }

  // ------------------------------------------------- Slack writes and undo
  {
    const rootTid = await threadIdOf("slack-root@test");
    const postTid = await threadIdOf("slack-post@test");
    const startRoot = await tagsOfThread(rootTid);
    const startPost = await tagsOfThread(postTid);
    const GENERAL = `#m=slack&q=${encodeURIComponent("tag:slack/acme/general")}`;
    const { context, page } = await open({ width: 1440, height: 900, hash: GENERAL, wait: ".stream-item" });
    const root = () => page.locator(".stream-item", { hasText: "Notes from the weekly telecon" });
    const post = () => page.locator(".stream-item", { hasText: "coffee machine" });
    check("the Slack rail has a Flagged search", (await page.locator(".rail-item", { hasText: /^Flagged/ }).count()) === 1);

    await root().hover();
    await root().locator(":scope > .stream-actions .stream-act", { hasText: "Mark read" }).click();
    await page.waitForFunction(() => !document.querySelector(".stream-item")?.classList.contains("is-unread"), null, { timeout: 5000 }).catch(() => {});
    let tags = await tagsOfThread(rootTid);
    check("Mark read in the stream clears the message's unread tag", !(await root().getAttribute("class")).includes("is-unread") && !tags["slack-root@test"].includes("unread") && tags["slack-reply@test"].includes("unread"));
    await page.keyboard.press("z");
    await page.waitForFunction(() => document.querySelector(".stream-item")?.classList.contains("is-unread"), null, { timeout: 5000 }).catch(() => {});
    check("z undoes the last change", (await root().getAttribute("class")).includes("is-unread") && JSON.stringify(await tagsOfThread(rootTid)) === JSON.stringify(startRoot));

    await post().hover();
    await post().locator(".stream-act", { hasText: /^Flag$/ }).click();
    await post().locator(".stream-flag").waitFor({ timeout: 5000 }).catch(() => {});
    check("Flag in the stream marks the message, with a label to undo it", (await post().locator(".stream-flag").count()) === 1 && (await post().locator(".stream-act", { hasText: "Unflag" }).count()) === 1 && (await tagsOfThread(postTid))["slack-post@test"].includes("flagged"));
    await page.locator(".toast-action", { hasText: "Undo" }).click();
    await page.waitForFunction(() => ![...document.querySelectorAll(".stream-item")].some((el) => el.querySelector(".stream-flag")), null, { timeout: 5000 }).catch(() => {});
    check("the toast's Undo removes the flag", (await post().locator(".stream-flag").count()) === 0 && JSON.stringify(await tagsOfThread(postTid)) === JSON.stringify(startPost));

    await root().locator(".stream-replies").click();
    await page.waitForSelector(".stream-reply");
    const bob = page.locator(".stream-reply", { hasText: "plot looks right" });
    await bob.hover();
    await bob.locator(".stream-act", { hasText: "Mark read" }).click();
    await page.waitForFunction(() => document.querySelector(".stream-new")?.textContent === "1 new", null, { timeout: 5000 }).catch(() => {});
    check("marking a reply read updates the new count and keeps the replies open", (await root().locator(".stream-new").innerText().catch(() => "")) === "1 new" && (await page.locator(".stream-reply").count()) === 2 && !(await bob.getAttribute("class")).includes("is-unread"));
    await page.keyboard.press("z");
    await page.waitForFunction(() => document.querySelector(".stream-new")?.textContent === "2 new", null, { timeout: 5000 }).catch(() => {});
    check("undo brings the reply back to unread", (await root().locator(".stream-new").innerText().catch(() => "")) === "2 new" && JSON.stringify(await tagsOfThread(rootTid)) === JSON.stringify(startRoot));
    await context.close();

    // The reader: u marks the thread read, then unread on its last message only; z twice
    // walks both changes back.
    const reader = await open({ width: 1440, height: 900, hash: `#m=slack&v=list&q=*&t=${rootTid}`, wait: ".reader .message" });
    const readButton = reader.page.locator(".reader .button-read");
    check("the reader offers Mark read on an unread thread", (await readButton.innerText()).includes("Mark read"));
    await reader.page.keyboard.press("u");
    await reader.page.waitForFunction(() => document.querySelector(".reader .button-read")?.textContent.includes("Mark unread"), null, { timeout: 5000 }).catch(() => {});
    tags = await tagsOfThread(rootTid);
    check("u marks the whole thread read", (await readButton.innerText()).includes("Mark unread") && Object.values(tags).every((t) => !t.includes("unread")));
    await reader.page.keyboard.press("u");
    await reader.page.waitForFunction(() => document.querySelector(".reader .button-read")?.textContent.includes("Mark read"), null, { timeout: 5000 }).catch(() => {});
    tags = await tagsOfThread(rootTid);
    check("u again marks only the last message unread", tags["slack-late@test"].includes("unread") && !tags["slack-root@test"].includes("unread") && !tags["slack-reply@test"].includes("unread"));
    await reader.page.keyboard.press("z");
    await reader.page.waitForFunction(() => document.querySelector(".reader .button-read")?.textContent.includes("Mark unread"), null, { timeout: 5000 }).catch(() => {});
    await reader.page.keyboard.press("z");
    await reader.page.waitForFunction(() => document.querySelector(".reader .button-read")?.textContent.includes("Mark read"), null, { timeout: 5000 }).catch(() => {});
    await reader.page.waitForTimeout(300);
    check("z twice restores the thread as it was", JSON.stringify(await tagsOfThread(rootTid)) === JSON.stringify(startRoot));
    await shot(reader.page, `${out}/desktop-light-slack-reader-actions.png`);
    await reader.context.close();
  }

  // ---------------------------------------------------------- screenshots
  const mixedTid = await threadIdOf("mixed0@test");
  const attachTid = await threadIdOf("attach@test");
  for (const scheme of ["light", "dark"]) {
    let { context, page } = await open({ width: 1440, height: 900, scheme, hash: `#q=*&t=${attachTid}` });
    await page.waitForSelector(".attachment");
    await shot(page, `${out}/desktop-${scheme}.png`);
    await page.locator("#search + button, button[aria-label='Search syntax help']").first().click();
    await shot(page, `${out}/desktop-${scheme}-syntax.png`);
    await page.keyboard.press("Escape");
    await page.goto(`${BASE}/#q=*&t=${mixedTid}`);
    await page.waitForSelector(".chip");
    await shot(page, `${out}/desktop-${scheme}-thread.png`);
    await page.goto(`${BASE}/#q=${encodeURIComponent("thread")}&t=${mixedTid}`);
    await page.waitForSelector(".chip");
    await shot(page, `${out}/desktop-${scheme}-search.png`);
    await context.close();

    ({ context, page } = await open({ width: 390, height: 844, scheme, hash: "#q=*" }));
    // Measure the placeholder against the field: comparing the string alone let a clipped
    // placeholder pass once the mode switch took part of the bar.
    const fit = await page.locator("#search").evaluate((input) => {
      const style = getComputedStyle(input);
      const ctx = document.createElement("canvas").getContext("2d");
      ctx.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      const room = input.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      return { text: input.placeholder, need: ctx.measureText(input.placeholder).width, room };
    });
    check(`phone search placeholder fits (${scheme})`, fit.text === "Search" && fit.need <= fit.room, JSON.stringify(fit));
    await shot(page, `${out}/mobile-${scheme}-list.png`);
    await page.goto(`${BASE}/#q=*&t=${attachTid}`);
    await page.waitForSelector(".attachment");
    await shot(page, `${out}/mobile-${scheme}-reader.png`);
    await context.close();
  }
  {
    const { context, page } = await open({ width: 900, height: 800, hash: `#q=*&t=${attachTid}` });
    await shot(page, `${out}/tablet-light.png`);
    const railBox = async () => page.locator(".rail").boundingBox();
    check("the tag drawer starts off screen", (await railBox()) === null || (await railBox()).x < 0 || !(await page.locator(".rail").isVisible()));
    await page.getByRole("button", { name: "Show tags" }).click();
    await page.waitForFunction(() => { const r = document.querySelector(".rail").getBoundingClientRect(); return r.left >= 0 && getComputedStyle(document.querySelector(".rail")).visibility === "visible"; }, null, { timeout: 2000 }).catch(() => {});
    const opened = await railBox();
    check("the tag drawer opens on screen", opened !== null && opened.x >= 0 && (await page.locator(".rail").isVisible()), JSON.stringify(opened));
    await shot(page, `${out}/tablet-light-drawer.png`);
    await page.locator(".scrim").click({ position: { x: 600, y: 400 } });
    await page.waitForFunction(() => !document.querySelector(".shell").classList.contains("rail-open"), null, { timeout: 2000 }).catch(() => {});
    check("tapping the scrim closes the drawer", !(await page.evaluate(() => document.querySelector(".shell").classList.contains("rail-open"))));
    await context.close();
  }
  {
    const { context, page } = await open({ width: 1440, height: 900, hash: `#q=${encodeURIComponent("from:nobody")}` });
    await page.waitForSelector(".state-box");
    await shot(page, `${out}/desktop-light-empty.png`);
    await context.close();
  }
  check("no console errors or CSP violations", consoleErrors.length === 0, consoleErrors.slice(0, 3).join(" | "));
} finally {
  await browser.close();
}
console.log(failures ? `\n${failures} check(s) failed` : "\nall checks passed");
process.exit(failures ? 1 : 0);
