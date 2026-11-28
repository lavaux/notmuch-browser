// The URL hash is the view state: #m=slack&v=list&q=<query>&t=<thread id>. Back and forward
// work and a thread can be linked. `m` is omitted for the mail mode, so links made before
// the Slack mode existed keep opening in mail. `v` is the Slack view: the stream unless it
// says `list`, so it is written only for the list.

export const DEFAULT_QUERY = "tag:inbox";

// The mode and the Slack view a caller gets when it does not name them: the ones last read
// or written. A hash that opens a thread does not change the kept view, so opening a thread
// from the stream and then following a rail link comes back to the stream.
let current = "mail";
let currentView = "stream";

export function defaultQuery(m) {
  return m === "slack" ? "*" : DEFAULT_QUERY;
}

function modeOf(value) {
  return value === "slack" ? "slack" : "mail";
}

function viewOf(value) {
  return value === "list" ? "list" : "stream";
}

// The one place that decides what the shell shows: the Slack stream, or the list and
// reader panes. A thread always opens in the panes.
export function layoutOf({ m, v, t }) {
  return modeOf(m) === "slack" && viewOf(v) === "stream" && !t ? "stream" : "panes";
}

export function read() {
  const params = new URLSearchParams(location.hash.replace(/^#/, ""));
  const m = modeOf(params.get("m"));
  const t = params.get("t") || null;
  current = m;
  // An old Slack link with a thread and no `v` keeps the view the user was in.
  const v = params.has("v") || !t ? viewOf(params.get("v")) : currentView;
  if (!t) currentView = v;
  return { m, q: params.get("q") || defaultQuery(m), t, v };
}

// Every in-app link goes through here, so it keeps the current mode and Slack view.
export function hashFor({ m = current, q, t = null, v = currentView }) {
  const params = new URLSearchParams();
  if (modeOf(m) !== "mail") params.set("m", modeOf(m));
  if (modeOf(m) === "slack" && viewOf(v) === "list") params.set("v", "list");
  params.set("q", q);
  if (t) params.set("t", t);
  return `#${params}`;
}

export function write(next, { replace = false } = {}) {
  const hash = hashFor(next);
  current = modeOf(next.m ?? current);
  if (next.v && !next.t) currentView = viewOf(next.v);
  if (hash === location.hash) return;
  if (replace) history.replaceState(null, "", hash);
  else location.hash = hash;
}

export function onChange(handler) {
  window.addEventListener("hashchange", () => handler(read()));
}
