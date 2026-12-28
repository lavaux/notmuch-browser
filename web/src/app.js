import { h } from "./dom.js";
import { api, ApiError } from "./api.js";
import * as router from "./router.js";
import { toast } from "./toast.js";
import { createAbout } from "./about.js";
import { createSidebar } from "./sidebar.js";
import { createTopbar } from "./topbar.js";
import { createThreadList } from "./threadlist.js";
import { createReader } from "./reader.js";
import { createStream } from "./stream.js";
import { queryTerms } from "./format.js";
import { scoped, isSlackThread, setSlackLabels } from "./scope.js";
import { loadEmoji } from "./emoji.js";

export function start(root) {
  let m = "mail";
  let q = router.DEFAULT_QUERY;
  let layout = "panes";
  let selected = null;
  let thread = null;
  let offset = 0;
  let searchAbort = null;
  let threadAbort = null;
  let countsTimer = null;

  const about = createAbout();
  const sidebar = createSidebar({ onSearch: (query) => go({ q: query, t: null }), onAbout: () => about.open() });
  const topbar = createTopbar({
    onSearch: (query) => go({ q: query, t: null }),
    onMode: (mode) => {
      if (mode !== m) go({ m: mode, q: router.defaultQuery(mode), t: null, v: "stream" });
    },
    onAbout: () => about.open(),
    onMenu: () => shell.classList.toggle("rail-open"),
  });
  const list = createThreadList({ onLoadMore: loadMore, onRetry: () => runSearch() });
  const reader = createReader({
    onFlag: toggleFlag,
    onRead: toggleRead,
    onAddTag: (tag) => editTags([tag], [], `Added tag ${tag}`),
    onRemoveTag: (tag) => editTags([], [tag], `Removed tag ${tag}`),
    onBack: () => go({ q, t: null }),
    onSearch: (query) => go({ q: query, t: null }),
  });
  const stream = createStream({ onTagMessage: tagMessage });
  const scrim = h("div", { class: "scrim", onclick: () => shell.classList.remove("rail-open") });
  const shell = h(
    "div",
    { class: "shell", "data-view": "list", "data-layout": "panes" },
    sidebar.el,
    list.el,
    reader.el,
    stream.el,
    scrim,
  );
  root.append(topbar.el, shell, about.el);

  // ----------------------------------------------------------------- navigation

  function go(next, options) {
    router.write(next, options);
    // A same-value write fires no hashchange, so apply directly in that case.
    apply(router.read());
  }

  function apply({ m: nextM, q: nextQ, t: nextT, v: nextV }) {
    shell.classList.remove("rail-open");
    const modeChanged = nextM !== m;
    const nextLayout = router.layoutOf({ m: nextM, v: nextV, t: nextT });
    const layoutChanged = nextLayout !== layout;
    layout = nextLayout;
    shell.dataset.layout = layout;
    if (modeChanged) {
      m = nextM;
      shell.dataset.mode = m;
      if (m === "slack") loadEmoji();
      topbar.setMode(m);
      sidebar.setMode(m);
      loadSavedCounts();
    }
    // A mode switch re-runs the search even when the query text is the same (`*` in both),
    // and so does a switch between the stream and the panes, which show different results.
    const queryChanged = nextQ !== q || modeChanged;
    if (queryChanged) {
      q = nextQ;
      reader.setTerms(queryTerms(q));
      topbar.setQuery(q);
      sidebar.setQuery(q);
      selected = null;
      reader.empty();
      thread = null;
    }
    if (layout === "stream") {
      if (queryChanged || layoutChanged) {
        if (searchAbort) searchAbort.abort();
        stream.load(q);
      }
    } else {
      stream.abort();
      // Coming back from the stream, the list may hold another query's threads.
      if (queryChanged || layoutChanged) runSearch();
    }
    if (nextT !== selected) openThread(nextT);
    shell.dataset.view = nextT ? "reader" : "list";
  }

  // --------------------------------------------------------------------- search

  async function runSearch() {
    if (searchAbort) searchAbort.abort();
    searchAbort = new AbortController();
    const signal = searchAbort.signal;
    offset = 0;
    list.set({ query: q, mode: m, threads: [], hasMore: false, status: "loading", error: null, selected });
    try {
      // Slack subjects show emoji: wait for the table (a local chunk) with the search.
      const [data] = await Promise.all([api.search(scoped(q, m), 0, signal), m === "slack" ? loadEmoji() : null]);
      offset = data.threads.length;
      list.set({ threads: data.threads, hasMore: data.has_more, status: "idle", loadingMore: false });
      if (selected) list.select(selected);
    } catch (err) {
      if (err.name === "AbortError") return;
      list.set({ status: "error", error: err });
    }
  }

  async function loadMore() {
    list.set({ loadingMore: true });
    try {
      const data = await api.search(scoped(q, m), offset);
      offset += data.threads.length;
      list.set({ threads: [...list.threads, ...data.threads], hasMore: data.has_more, loadingMore: false });
      if (selected) list.select(selected);
    } catch (err) {
      list.set({ loadingMore: false });
      toast(err.message, { kind: "error", actions: [{ label: "Retry", run: loadMore }] });
    }
  }

  // --------------------------------------------------------------------- thread

  async function openThread(id) {
    if (threadAbort) threadAbort.abort();
    selected = id;
    list.select(id);
    shell.dataset.view = id ? "reader" : "list";
    if (!id) {
      thread = null;
      reader.empty();
      return;
    }
    threadAbort = new AbortController();
    reader.loading();
    try {
      thread = await api.thread(id, threadAbort.signal);
      if (isSlackThread(thread.messages.flatMap((msg) => msg.tags))) await loadEmoji();
      if (selected !== id) return;
      reader.show(thread);
    } catch (err) {
      if (err.name === "AbortError") return;
      thread = null;
      reader.error(err, () => openThread(id));
    }
  }

  // ----------------------------------------------------------------- tag edits

  function threadTagSet() {
    return new Set(reader.tagsOf());
  }

  // Apply the message ids a write reported, in the given direction (+1 apply, -1 undo), to
  // every view that shows those messages.
  function applyChanged(changed, direction) {
    applyLocal(changed, direction);
    stream.patch(changed, direction);
  }

  function applyLocal(changed, direction) {
    if (!thread) return;
    const byId = new Map(thread.messages.map((m) => [m.id, m]));
    const edit = (kind, sign) => {
      for (const [tag, ids] of Object.entries(changed[kind] || {})) {
        for (const id of ids) {
          const msg = byId.get(id);
          if (!msg) continue;
          const adding = (kind === "add") === (sign > 0);
          const has = msg.tags.includes(tag);
          if (adding && !has) msg.tags.push(tag);
          if (!adding && has) msg.tags = msg.tags.filter((t) => t !== tag);
        }
      }
    };
    edit("add", direction);
    edit("remove", direction);
    reader.retag();
    list.patchTags(thread.thread, reader.tagsOf());
  }

  function inverse(changed) {
    const merged = new Map();
    const entry = (id) => {
      if (!merged.has(id)) merged.set(id, { id, add: [], remove: [] });
      return merged.get(id);
    };
    for (const [tag, ids] of Object.entries(changed.add || {})) for (const id of ids) entry(id).remove.push(tag);
    for (const [tag, ids] of Object.entries(changed.remove || {})) for (const id of ids) entry(id).add.push(tag);
    return [...merged.values()];
  }

  function fail(err, retry) {
    const busy = err instanceof ApiError && err.kind === "busy";
    // The server says whether a busy write can still land, so its message shows as is.
    toast(err.message, {
      kind: busy ? "busy" : "error",
      actions: retry ? [{ label: "Try again", run: retry }] : [],
      duration: 12000,
    });
  }

  // Every write goes through here: it applies what the server reports as changed, offers
  // Undo on a toast, and keeps the change on a short stack that `z` walks back.
  const undoStack = [];
  const UNDO_DEPTH = 20;

  async function write(request, label, retry) {
    try {
      const { changed } = await request();
      const touched = Object.values(changed.add).concat(Object.values(changed.remove)).some((ids) => ids.length);
      if (!touched) {
        toast("No change: every message already had that tag state.", { duration: 4000 });
        return;
      }
      applyChanged(changed, +1);
      refreshSidebarSoon();
      const entry = { changed, label, undone: false };
      undoStack.push(entry);
      if (undoStack.length > UNDO_DEPTH) undoStack.shift();
      toast(label, {
        actions: [{ label: "Undo", icon: "undo", run: () => undo(entry) }],
      });
    } catch (err) {
      fail(err, retry);
    }
  }

  function editTags(add, remove, label) {
    if (!thread) return;
    const id = thread.thread;
    write(() => api.tagThread(id, add, remove), label, () => editTags(add, remove, label));
  }

  function tagMessage(id, add, remove, label) {
    write(() => api.tagMessage(id, add, remove), label, () => tagMessage(id, add, remove, label));
  }

  async function undo(entry) {
    if (entry.undone) return;
    entry.undone = true;
    const at = undoStack.indexOf(entry);
    if (at >= 0) undoStack.splice(at, 1);
    try {
      await api.tagMessages(inverse(entry.changed));
      applyChanged(entry.changed, -1);
      refreshSidebarSoon();
      toast(`Undone: ${entry.label}.`, { duration: 3000 });
    } catch (err) {
      entry.undone = false;
      if (at >= 0) undoStack.splice(at, 0, entry);
      fail(err, () => undo(entry));
    }
  }

  function undoLast() {
    const entry = undoStack[undoStack.length - 1];
    if (entry) undo(entry);
    else toast("Nothing to undo.", { duration: 3000 });
  }

  // Mark read clears the whole thread. Mark unread marks only its last message, so the
  // thread shows as unread without every reply turning new.
  function toggleRead() {
    if (!thread) return;
    if (threadTagSet().has("unread")) {
      editTags([], ["unread"], "Marked read");
      return;
    }
    const last = thread.messages[thread.messages.length - 1];
    if (last) tagMessage(last.id, ["unread"], [], "Marked unread");
  }

  function toggleFlag() {
    if (!thread) return;
    const flagged = threadTagSet().has("flagged");
    editTags(flagged ? [] : ["flagged"], flagged ? ["flagged"] : [], flagged ? "Thread unflagged" : "Thread flagged");
  }

  // ------------------------------------------------------------------- sidebar

  async function loadTags() {
    try {
      // Names are a nicety: without them the rail shows the DM ids, as before
      const [{ tags }, { labels }] = await Promise.all([
        api.tags(),
        api.slackLabels().catch(() => ({ labels: {} })),
      ]);
      setSlackLabels(labels);
      sidebar.setTags(tags);
      reader.setKnownTags(tags);
    } catch (err) {
      sidebar.setTags([], err.message);
    }
  }

  async function loadCounts() {
    try {
      const { counts } = await api.tagCounts();
      sidebar.setCounts(counts);
    } catch (_err) {
      sidebar.setCounts({});
    }
  }

  // Unread counts of the saved searches, scoped to the mode. The cached per-tag counts
  // cannot serve these: tag:unread there counts Slack and mail together.
  const SAVED_COUNTS = {
    mail: { unread: "tag:unread and not tag:slack", flagged: "tag:flagged and tag:unread and not tag:slack" },
    slack: {
      unread: "tag:slack and tag:unread",
      "slack/dm": "tag:slack/dm and tag:unread",
      flagged: "tag:flagged and tag:unread and tag:slack",
    },
  };

  async function loadSavedCounts() {
    const mode = m;
    const entries = Object.entries(SAVED_COUNTS[mode]);
    try {
      const results = await Promise.all(entries.map(([, query]) => api.count(query, "threads")));
      if (mode !== m) return;
      sidebar.setSavedCounts(Object.fromEntries(entries.map(([key], i) => [key, results[i].count])));
    } catch (_err) {
      if (mode === m) sidebar.setSavedCounts({});
    }
  }

  function refreshSidebarSoon() {
    clearTimeout(countsTimer);
    countsTimer = setTimeout(() => {
      loadTags();
      loadCounts();
      loadSavedCounts();
    }, 1500);
  }

  // ------------------------------------------------------------------ keyboard

  document.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    // The keys act on the mail behind a modal dialog, where the change would go unseen.
    if (document.querySelector("dialog[open]")) return;
    const target = event.target;
    const typing = target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
    if (typing) return;
    switch (event.key) {
      case "/":
        event.preventDefault();
        topbar.focusSearch();
        break;
      case "j":
      case "k": {
        if (layout === "stream") return;
        const threads = list.threads;
        if (!threads.length) return;
        const index = threads.findIndex((t) => t.thread === selected);
        const next = event.key === "j" ? Math.min(index + 1, threads.length - 1) : Math.max(index - 1, 0);
        const target2 = threads[index < 0 ? 0 : next];
        if (target2) go({ q, t: target2.thread }, { replace: true });
        break;
      }
      case "f":
        if (layout === "panes") toggleFlag();
        break;
      case "u":
        if (layout === "panes") toggleRead();
        break;
      case "z":
        undoLast();
        break;
      case "t":
        if (thread) {
          event.preventDefault();
          reader.focusTagInput();
        }
        break;
      default:
    }
  });

  router.onChange(apply);
  const initial = router.read();
  router.write(initial, { replace: true });
  q = null; // force the first apply to run a search
  m = null; // and to set the mode everywhere
  apply(initial);
  loadTags();
  loadCounts();
}
