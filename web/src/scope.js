// Slack messages imported by slack2notmuch carry tag:slack. The Mail mode hides them and the
// Slack mode shows only them, by wrapping the user's query. The query the user typed is
// what the search field and the list head show; only the API sees the scoped form.

// Whether every `)` outside double quotes closes an earlier `(` and none stays open. Only
// then can the query sit inside the wrapper's parentheses without escaping them.
export function balanced(query) {
  let depth = 0;
  let quoted = false;
  for (const c of query) {
    if (c === '"') quoted = !quoted;
    else if (quoted) continue;
    else if (c === "(") depth += 1;
    else if (c === ")" && --depth < 0) return false;
  }
  return depth === 0 && !quoted;
}

// notmuch reads `*` as "every message" only when it is the whole query: `(*) and x`
// matches nothing. So `*` and an empty query are replaced, not wrapped.
// A query with unbalanced parentheses is sent as typed: wrapped, its stray `)` could close
// the wrapper (`(foo AND () and not tag:slack` parses and matches nothing), while alone it
// gets notmuch's syntax error, which the list shows.
export function scoped(q, m) {
  const filter = m === "slack" ? "tag:slack" : "not tag:slack";
  const query = (q || "").trim();
  if (!query || query === "*") return filter;
  if (!balanced(query)) return query;
  return `${filter} and (${query})`;
}

// Tags written by slack2notmuch: slack, slack/<ws>, slack/<ws>/<channel>, slack/dm.
export function isSlackTag(tag) {
  return tag === "slack" || tag.startsWith("slack/");
}

// { ws, channel } for a slack/<ws>/<channel> tag, else null.
export function slackChannel(tag) {
  const parts = tag.split("/");
  if (parts.length !== 3 || parts[0] !== "slack") return null;
  return { ws: parts[1], channel: parts[2] };
}

// Display names slack2notmuch recorded for channel tags (1:1 DMs: the other person).
// The tag itself stays the id; a tag with no name shows its channel part.
let slackLabels = {};

export function setSlackLabels(labels) {
  slackLabels = labels || {};
}

// The name recorded for a slack/<ws>/<channel> tag, or null.
export function slackLabel(tag) {
  return Object.hasOwn(slackLabels, tag) ? slackLabels[tag] : null;
}

export function isSlackThread(tags) {
  return (tags || []).includes("slack");
}
