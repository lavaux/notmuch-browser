// Builds web/src/emoji-table.json, the Slack emoji names the UI turns into emoji, from the
// iamcal emoji-datasource list that Slack's own names follow. The package is not a
// dependency; fetch the pinned version once and pass its emoji.json:
//
//   npx --yes --package emoji-datasource@16.0.0 -- node -e 0     # or npm install it anywhere
//   node scripts/emoji_table.mjs path/to/emoji-datasource/emoji.json
//
// Table format: name -> the emoji, or [emoji, tones] for one that takes a skin tone, where
// tones is 1 when Slack's rule gives every tone (the modifier goes after the first code
// point, replacing a U+FE0F there) and otherwise an object of the exact sequences by tone
// number, "2" to "6" as in `:name::skin-tone-N:`.
import { readFileSync, writeFileSync } from "node:fs";

const source = process.argv[2];
if (!source) {
  console.error("usage: node scripts/emoji_table.mjs <emoji-datasource/emoji.json>");
  process.exit(2);
}
const TONES = { 2: "1F3FB", 3: "1F3FC", 4: "1F3FD", 5: "1F3FE", 6: "1F3FF" };
const chars = (hex) => String.fromCodePoint(...hex.split("-").map((c) => parseInt(c, 16)));

export function withTone(emoji, modifier) {
  const points = [...emoji];
  const rest = points.slice(1);
  if (rest[0] === "️") rest.shift();
  return points[0] + modifier + rest.join("");
}

const table = {};
let toned = 0;
let exceptions = 0;
for (const e of JSON.parse(readFileSync(source, "utf8"))) {
  if (e.obsoleted_by) continue;
  const emoji = chars(e.unified);
  let value = emoji;
  if (e.skin_variations) {
    toned += 1;
    const exact = {};
    let ruleHolds = true;
    for (const [n, hex] of Object.entries(TONES)) {
      const variant = e.skin_variations[hex];
      if (!variant) continue;
      exact[n] = chars(variant.unified);
      if (exact[n] !== withTone(emoji, chars(hex))) ruleHolds = false;
    }
    if (!ruleHolds) exceptions += 1;
    value = [emoji, ruleHolds ? 1 : exact];
  }
  for (const name of e.short_names) table[name] = value;
}
const out = new URL("../web/src/emoji-table.json", import.meta.url);
const text = JSON.stringify(table);
writeFileSync(out, text + "\n");
console.log(`${Object.keys(table).length} names, ${toned} with skin tones (${exceptions} stored exactly), ${text.length} bytes`);
