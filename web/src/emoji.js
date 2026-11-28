// Slack writes emoji as shortcodes (`:warning:`, `:+1::skin-tone-3:`). Slack text shows
// them as emoji; the stored text and the search index keep the shortcodes, so searching
// `warning` still finds `:warning:`. The name table (scripts/emoji_table.mjs) loads as its
// own chunk, only once the Slack mode is used.

import { h } from "./dom.js";

let table = null;
let loading = null;

export function loadEmoji() {
  if (!loading) {
    loading = import(/* webpackChunkName: "emoji" */ "./emoji-table.json")
      .then((mod) => {
        table = mod.default || mod;
      })
      .catch(() => {
        // Without the table the shortcodes stay as written; let a later call retry.
        loading = null;
      });
  }
  return loading;
}

const TONES = { 2: "\u{1F3FB}", 3: "\u{1F3FC}", 4: "\u{1F3FD}", 5: "\u{1F3FE}", 6: "\u{1F3FF}" };
// A name between colons, not glued to a word on either side, with Slack's optional tone.
const SHORTCODE = /(?<![A-Za-z0-9]):([a-z0-9_+'-]+):(?::skin-tone-([2-6]):)?(?![A-Za-z0-9])/g;

function emojiFor(name, tone) {
  const entry = table[name];
  if (entry == null) return null;
  if (typeof entry === "string") return entry;
  const [emoji, tones] = entry;
  if (!tone) return emoji;
  if (tones !== 1) return tones[tone] || emoji;
  // Slack's rule: the modifier follows the first code point, replacing a U+FE0F there.
  const points = [...emoji];
  const rest = points.slice(1);
  if (rest[0] === "️") rest.shift();
  return points[0] + TONES[tone] + rest.join("");
}

// Split text into strings and emoji nodes. `wrap` turns each plain string into nodes (for
// the search highlight). Before the table has loaded, the text comes back as one string.
export function emojiNodes(text, wrap = (s) => s) {
  if (!table || !text.includes(":")) return [wrap(text)];
  const out = [];
  let last = 0;
  for (const match of text.matchAll(SHORTCODE)) {
    const [code, name, tone] = match;
    const emoji = emojiFor(name, tone);
    let node = null;
    if (emoji) {
      node = h("span", { class: "emoji", role: "img", "aria-label": name.replace(/[_-]/g, " "), title: code }, emoji);
    } else if (/[a-z]/.test(name)) {
      // A workspace's own emoji: the export carries no image, so show its name, set apart.
      node = h("span", { class: "emoji-custom", title: "Custom Slack emoji" }, code);
    }
    if (!node) continue;
    if (match.index > last) out.push(wrap(text.slice(last, match.index)));
    out.push(node);
    last = match.index + code.length;
  }
  if (last < text.length) out.push(wrap(text.slice(last)));
  return out;
}
