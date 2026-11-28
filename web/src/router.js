// The URL hash is the view state: #m=slack&q=<query>&t=<thread id>. Back and forward work
// and a thread can be linked. `m` is omitted for the mail mode, so links made before the
// Slack mode existed keep opening in mail.

export const DEFAULT_QUERY = "tag:inbox";

// The mode a caller gets when it does not name one: the one last read or written.
let current = "mail";

export function defaultQuery(m) {
  return m === "slack" ? "*" : DEFAULT_QUERY;
}

function modeOf(value) {
  return value === "slack" ? "slack" : "mail";
}

export function read() {
  const params = new URLSearchParams(location.hash.replace(/^#/, ""));
  const m = modeOf(params.get("m"));
  current = m;
  return { m, q: params.get("q") || defaultQuery(m), t: params.get("t") || null };
}

// Every in-app link goes through here, so it keeps the current mode.
export function hashFor({ m = current, q, t = null }) {
  const params = new URLSearchParams();
  if (modeOf(m) !== "mail") params.set("m", modeOf(m));
  params.set("q", q);
  if (t) params.set("t", t);
  return `#${params}`;
}

export function write(next, { replace = false } = {}) {
  const hash = hashFor(next);
  current = modeOf(next.m ?? current);
  if (hash === location.hash) return;
  if (replace) history.replaceState(null, "", hash);
  else location.hash = hash;
}

export function onChange(handler) {
  window.addEventListener("hashchange", () => handler(read()));
}
