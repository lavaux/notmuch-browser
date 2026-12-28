import { h, clear } from "./dom.js";
import { icon } from "./icons.js";
import { tagQuery } from "./format.js";
import { tagTone } from "./hue.js";
import { hashFor } from "./router.js";
import { isSlackTag, slackChannel, slackLabel } from "./scope.js";

// `count` names the key of the mode-scoped saved counts (setSavedCounts) or, for Inbox,
// the per-tag counts (setCounts), which need no scoping because Slack messages never
// carry tag:inbox.
const SAVED = {
  mail: [
    { label: "Inbox", tag: "inbox", query: "tag:inbox", icon: "inbox", tone: { "data-tone": "accent" } },
    { label: "Unread", saved: "unread", query: "tag:unread", icon: "mail", tone: { "data-tone": "accent" } },
    { label: "Flagged", saved: "flagged", query: "tag:flagged", icon: "flag", tone: { "data-tone": "flag" } },
    { label: "All mail", query: "*", icon: "stack", tone: { "data-tone": "quiet" } },
  ],
  slack: [
    { label: "Unread", saved: "unread", query: "tag:unread", icon: "mail", tone: { "data-tone": "accent" } },
    { label: "Direct messages", saved: "slack/dm", query: "tag:slack/dm", icon: "chat", tone: { "data-tone": "quiet" } },
    { label: "Flagged", saved: "flagged", query: "tag:flagged", icon: "flag", tone: { "data-tone": "flag" } },
    { label: "All Slack", query: "*", icon: "stack", tone: { "data-tone": "quiet" } },
  ],
};

export function createSidebar({ onSearch, onAbout }) {
  const el = h("nav", { class: "rail", "aria-label": "Saved searches and tags" });
  // Shown on phones only, where the top bar has no room for its About button.
  const about = h("button", { class: "rail-item rail-about", type: "button", "aria-haspopup": "dialog", onclick: onAbout }, icon("info", 18), h("span", { class: "rail-label" }, "About notmuch-browser"));
  let tags = [];
  let counts = null;
  let savedCounts = {};
  let query = "";
  let mode = "mail";
  let tagsError = null;

  function item({ label, query: q, icon: name, count, tone }) {
    const active = q === query;
    return h(
      "a",
      {
        class: `rail-item${active ? " is-active" : ""}`,
        href: hashFor({ q }),
        "aria-current": active ? "page" : null,
        ...tone,
        onclick: (event) => {
          event.preventDefault();
          onSearch(q);
        },
      },
      icon(name, 18),
      // A long name (a group DM's people) is cut by the rail: hover shows it whole
      h("span", { class: "rail-label", title: label }, label),
      count ? h("span", { class: "rail-count", title: `${count} unread threads` }, count.toLocaleString()) : null,
    );
  }

  const unread = (tag) => (counts && tag ? counts[tag] : null);

  function savedList() {
    return h(
      "ul",
      { class: "rail-list" },
      SAVED[mode].map((s) => h("li", {}, item({ ...s, count: s.saved ? savedCounts[s.saved] : unread(s.tag) }))),
    );
  }

  function mailTags() {
    const saved = new Set(["inbox", "unread", "flagged"]);
    const rest = tags.filter((t) => !saved.has(t) && !isSlackTag(t)).sort((a, b) => a.localeCompare(b));
    return [
      h("h2", { class: "rail-heading" }, "Tags"),
      h(
        "ul",
        { class: "rail-list" },
        rest.map((t) => h("li", {}, item({ label: t, query: tagQuery(t), icon: "tag", count: unread(t), tone: tagTone(t) }))),
      ),
    ];
  }

  // One heading per workspace, its channels below, from slack/<ws>/<channel> tags.
  function slackChannels() {
    const byWs = new Map();
    for (const t of tags) {
      const ch = slackChannel(t);
      if (!ch) continue;
      if (!byWs.has(ch.ws)) byWs.set(ch.ws, []);
      // A named tag is a DM: show the person, with the DM icon
      const name = slackLabel(t);
      byWs.get(ch.ws).push({ tag: t, ...ch, label: name || ch.channel, dm: name !== null });
    }
    if (!byWs.size) {
      return [h("p", { class: "rail-note" }, "No Slack messages yet. Import an export with slack2notmuch.")];
    }
    return [...byWs.keys()].sort((a, b) => a.localeCompare(b)).flatMap((ws) => [
      h("h2", { class: "rail-heading" }, ws),
      h(
        "ul",
        { class: "rail-list" },
        byWs
          .get(ws)
          .sort((a, b) => a.label.localeCompare(b.label))
          .map((c) =>
            h(
              "li",
              {},
              item({
                label: c.label,
                query: tagQuery(c.tag),
                icon: c.dm ? "chat" : "hash",
                count: unread(c.tag),
                tone: tagTone(c.tag),
              }),
            ),
          ),
      ),
    ]);
  }

  function render() {
    clear(el);
    el.append(savedList());
    if (tagsError) {
      el.append(h("p", { class: "rail-note" }, tagsError));
    } else if (!tags.length) {
      el.append(h("p", { class: "rail-note" }, "Loading tags…"));
    } else {
      el.append(...(mode === "slack" ? slackChannels() : mailTags()));
    }
    if (counts == null && tags.length) {
      el.append(h("p", { class: "rail-note rail-note-quiet" }, "Counting unread threads…"));
    }
    el.append(about);
  }

  render();
  return {
    el,
    setQuery(q) {
      query = q;
      render();
    },
    setMode(m) {
      mode = m;
      savedCounts = {};
      render();
    },
    setTags(list, error) {
      tags = list || [];
      tagsError = error || null;
      render();
    },
    setCounts(value) {
      counts = value;
      render();
    },
    setSavedCounts(value) {
      savedCounts = value || {};
      render();
    },
  };
}
