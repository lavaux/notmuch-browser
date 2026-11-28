// The Slack stream: the messages of a Slack query in chat order, oldest at the top and the
// newest at the bottom, where the view opens. A message with replies unfolds them in place.
// Reading changes nothing: no tag is written from here.

import { h, clear, append } from "./dom.js";
import { api } from "./api.js";
import { initials, hueOf, personKey, tagTone } from "./hue.js";
import { displayName, fullDate, queryTerms } from "./format.js";
import { hashFor } from "./router.js";
import { scoped, slackChannel } from "./scope.js";
import { textBody, inlineImages, attachments } from "./reader.js";
import { listTitle, viewSwitch } from "./threadlist.js";
import { toast } from "./toast.js";
import { icon } from "./icons.js";
import { loadEmoji } from "./emoji.js";

// Within this many pixels of the end counts as "at the newest message".
const BOTTOM_SLACK = 8;
const MAX_REPLY_AVATARS = 3;
// Consecutive messages of one sender closer than this share one header, as in Slack.
const GROUP_SECONDS = 10 * 60;

function channelOf(tags) {
  for (const tag of tags) {
    const channel = slackChannel(tag);
    if (channel) return { ...channel, tag };
  }
  return null;
}

function dayKey(timestamp) {
  const d = new Date(timestamp * 1000);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

function dayLabel(timestamp) {
  return new Date(timestamp * 1000).toLocaleDateString(undefined, {
    weekday: "long",
    year: "numeric",
    month: "long",
    day: "numeric",
  });
}

function clock(timestamp) {
  return new Date(timestamp * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

function shortDate(timestamp) {
  return new Date(timestamp * 1000).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function avatar(from) {
  const name = displayName(from) || "?";
  return h("span", { class: "avatar", "data-hue": hueOf(personKey(from) || name), "aria-hidden": "true" }, initials(name));
}

// One message as the stream shows it: avatar, name, time, then the text and images,
// never the HTML frame. Used for the root of each thread and for the unfolded replies.
function messageParts(msg, terms) {
  const name = displayName(msg.headers.from) || "(unknown sender)";
  const unread = msg.tags.includes("unread");
  const head = h(
    "div",
    { class: "stream-head" },
    avatar(msg.headers.from),
    h("span", { class: "stream-from" }, name),
    h("time", { class: "stream-time", title: fullDate(msg.timestamp) }, clock(msg.timestamp)),
    msg.tags.includes("flagged")
      ? h("span", { class: "stream-flag" }, icon("flagFilled", 14), h("span", { class: "sr-only" }, "Flagged"))
      : null,
  );
  let body;
  if (!msg.text_is_empty) body = h("div", { class: "message-body" }, textBody(msg.text, terms, { emoji: true }));
  else body = h("p", { class: "stream-note" }, msg.has_html ? "HTML message: open the thread to read it." : "No text content.");
  return [
    unread ? h("span", { class: "sr-only" }, "Unread.") : null,
    h("span", { class: "stream-marker", "aria-hidden": "true" }),
    head,
    body,
    inlineImages(msg),
    attachments(msg),
  ];
}

export function createStream({ onTagMessage }) {
  const head = h("div", { class: "list-head stream-top" });
  const body = h("div", { class: "stream-body", "aria-label": "Messages", tabindex: "-1" });
  const el = h("section", { class: "stream", "aria-label": "Slack messages" }, head, body);

  let q = "*";
  let terms = [];
  let items = [];
  let older = null; // the cursor of the page before the oldest one shown
  let hasOlder = false;
  let total = 0;
  let status = "idle";
  let error = null;
  let loadingOlder = false;
  let abort = null;
  let atBottom = true;
  const replies = new Map(); // thread id -> loaded thread
  const open = new Set(); // thread ids whose replies are unfolded
  let feed = null;
  let olderButton = null;

  body.addEventListener("scroll", () => {
    atBottom = body.scrollHeight - body.scrollTop - body.clientHeight < BOTTOM_SLACK;
  });

  function headText() {
    if (status === "loading") return "Loading…";
    if (status === "error") return "Could not load";
    if (!total) return "No threads";
    return `${total} thread${total === 1 ? "" : "s"}`;
  }

  function renderHead() {
    clear(head);
    const { all, text } = listTitle(q, "slack");
    append(head, [
      h("span", { class: all ? "list-title" : "list-query", title: q }, text),
      h("span", { class: "list-count" }, headText()),
      viewSwitch(q, "stream"),
    ]);
  }

  // A #channel label only helps when the loaded messages come from more than one channel.
  function manyChannels() {
    return new Set(items.map((item) => channelOf(item.tags)?.tag)).size > 1;
  }

  function scrollToEnd() {
    body.scrollTop = body.scrollHeight;
    atBottom = true;
  }

  // An image that loads while the view sits at the newest message keeps it there.
  function pinImages(root) {
    for (const img of root.querySelectorAll("img")) {
      if (img.complete) continue;
      img.addEventListener("load", () => {
        if (atBottom) scrollToEnd();
      }, { once: true });
    }
  }

  // Read and flag for one message. Writes go through the app, which offers Undo and
  // calls patch() with what changed. The labels name the action, not the colour.
  function messageActions(msg) {
    const unread = msg.tags.includes("unread");
    const flagged = msg.tags.includes("flagged");
    const button = (key, label, run) =>
      h("button", { class: "stream-act", type: "button", "data-focus-key": `${msg.id}\n${key}`, onclick: run }, label);
    return [
      button("read", unread ? "Mark read" : "Mark unread", () =>
        unread ? onTagMessage(msg.id, [], ["unread"], "Marked read") : onTagMessage(msg.id, ["unread"], [], "Marked unread"),
      ),
      button("flag", flagged ? "Unflag" : "Flag", () =>
        flagged ? onTagMessage(msg.id, [], ["flagged"], "Unflagged") : onTagMessage(msg.id, ["flagged"], [], "Flagged"),
      ),
    ];
  }

  function fillReplies(container, thread) {
    clear(container);
    for (const msg of thread.messages.slice(1)) {
      append(container, [
        h(
          "article",
          {
            class: `stream-reply${msg.tags.includes("unread") ? " is-unread" : ""}`,
            "aria-label": `Reply from ${displayName(msg.headers.from)}`,
          },
          messageParts(msg, terms),
          h("div", { class: "stream-actions" }, messageActions(msg)),
        ),
      ]);
    }
    pinImages(container);
  }

  function repliesButton(item, container) {
    const count = item.replies;
    const unreadReplies = item.unread_replies;
    const label = () => (open.has(item.thread) ? `Hide ${count} ${count === 1 ? "reply" : "replies"}` : `${count} ${count === 1 ? "reply" : "replies"}`);
    const text = h("span", { class: "stream-replies-label" }, label());
    const button = h(
      "button",
      {
        class: "stream-replies",
        type: "button",
        "aria-expanded": String(open.has(item.thread)),
        "aria-controls": container.id,
      },
      h(
        "span",
        { class: "stream-reply-avatars", "aria-hidden": "true" },
        item.reply_authors.slice(0, MAX_REPLY_AVATARS).map(avatar),
      ),
      text,
      unreadReplies ? h("span", { class: "stream-new" }, `${unreadReplies} new`) : null,
      item.last_reply ? h("span", { class: "stream-last" }, `Last reply ${shortDate(item.last_reply)}`) : null,
    );
    button.addEventListener("click", async () => {
      if (open.has(item.thread)) {
        open.delete(item.thread);
        container.hidden = true;
        button.setAttribute("aria-expanded", "false");
        text.textContent = label();
        return;
      }
      let thread = replies.get(item.thread);
      if (!thread) {
        button.disabled = true;
        text.textContent = "Loading replies…";
        const token = abort;
        try {
          thread = await api.thread(item.thread, token && token.signal);
          replies.set(item.thread, thread);
        } catch (err) {
          if (err.name === "AbortError") return;
          button.disabled = false;
          text.textContent = label();
          toast(err.message, { kind: "error", actions: [{ label: "Retry", run: () => button.click() }] });
          return;
        }
        button.disabled = false;
      }
      fillReplies(container, thread);
      open.add(item.thread);
      container.hidden = false;
      button.setAttribute("aria-expanded", "true");
      text.textContent = label();
    });
    // Re-rendered after a write: unfolded replies stay unfolded.
    if (open.has(item.thread) && replies.has(item.thread)) {
      fillReplies(container, replies.get(item.thread));
      container.hidden = false;
    }
    return button;
  }

  function itemEl(item, continued) {
    const root = item.root;
    const unread = root.tags.includes("unread");
    const channel = channelOf(item.tags);
    const container = h("div", { class: "stream-thread", id: `replies-${item.thread}`, hidden: true });
    const parts = messageParts(root, terms);
    // Always present, shown only when the feed spans several channels (see setChannels).
    if (channel) {
      const head = parts[2];
      head.insertBefore(h("span", { class: "stream-channel", ...tagTone(channel.tag) }, `#${channel.channel}`), head.querySelector(".stream-time"));
    }
    const article = h(
      "article",
      {
        class: `stream-item${unread ? " is-unread" : ""}${continued ? " is-continued" : ""}`,
        "data-thread": item.thread,
        "data-timestamp": root.timestamp,
        "aria-label": `Message from ${displayName(root.headers.from)}`,
      },
      parts,
      h(
        "div",
        { class: "stream-actions" },
        item.replies ? repliesButton(item, container) : null,
        messageActions(root),
        h("a", { class: "stream-act stream-open", href: hashFor({ m: "slack", q, t: item.thread }) }, "Open thread"),
      ),
      container,
    );
    return article;
  }

  // Items with a day heading before each new day. The heading carries its day key, so a
  // page of older messages can drop the heading it would repeat.
  function itemNodes(list) {
    const out = document.createDocumentFragment();
    let day = null;
    let prev = null;
    for (const item of list) {
      const key = dayKey(item.root.timestamp);
      let continued = false;
      if (key !== day) {
        day = key;
        out.append(h("h2", { class: "stream-day", "data-day": key }, h("span", {}, dayLabel(item.root.timestamp))));
      } else if (prev) {
        continued =
          !prev.replies &&
          personKey(prev.root.headers.from) === personKey(item.root.headers.from) &&
          channelOf(prev.tags)?.tag === channelOf(item.tags)?.tag &&
          item.root.timestamp - prev.root.timestamp < GROUP_SECONDS;
      }
      out.append(itemEl(item, continued));
      prev = item;
    }
    return out;
  }

  function setChannels() {
    if (feed) feed.classList.toggle("shows-channels", manyChannels());
  }

  function render() {
    renderHead();
    clear(body);
    feed = null;
    olderButton = null;
    body.removeAttribute("aria-busy");
    if (status === "loading") {
      body.setAttribute("aria-busy", "true");
      body.append(h("p", { class: "state-note" }, "Loading the messages…"));
      return;
    }
    if (status === "error") {
      body.append(
        h(
          "div",
          { class: "state-box", role: "alert" },
          h("p", { class: "state-title" }, "The messages did not load"),
          h("p", {}, error ? error.message : "Something went wrong."),
          h("button", { class: "button", type: "button", onclick: () => load(q) }, "Try again"),
        ),
      );
      return;
    }
    if (!items.length) {
      body.append(
        h(
          "div",
          { class: "state-box" },
          h("p", { class: "state-title" }, "No Slack messages match"),
          h("p", {}, "Check the spelling, widen a date range, or open the syntax help next to the search field."),
        ),
      );
      return;
    }
    if (hasOlder) {
      olderButton = h(
        "button",
        { class: "button", type: "button", disabled: loadingOlder, onclick: loadOlder },
        loadingOlder ? "Loading…" : "Show older messages",
      );
      body.append(h("div", { class: "stream-older" }, olderButton));
    }
    feed = h("div", { class: "stream-feed" }, itemNodes(items));
    setChannels();
    body.append(feed);
    pinImages(feed);
  }

  async function load(query) {
    if (abort) abort.abort();
    abort = new AbortController();
    const signal = abort.signal;
    q = query;
    terms = queryTerms(q);
    items = [];
    older = null;
    hasOlder = false;
    total = 0;
    loadingOlder = false;
    replies.clear();
    open.clear();
    status = "loading";
    error = null;
    render();
    try {
      const [data] = await Promise.all([api.stream(scoped(q, "slack"), null, signal), loadEmoji()]);
      items = data.items;
      older = data.older;
      hasOlder = data.has_older;
      total = data.total;
      status = "idle";
      render();
      scrollToEnd();
    } catch (err) {
      if (err.name === "AbortError") return;
      status = "error";
      error = err;
      render();
    }
  }

  async function loadOlder() {
    if (loadingOlder) return;
    const signal = abort && abort.signal;
    loadingOlder = true;
    if (olderButton) {
      olderButton.disabled = true;
      olderButton.textContent = "Loading…";
    }
    try {
      const data = await api.stream(scoped(q, "slack"), older, signal);
      const seen = new Set(items.map((item) => item.thread));
      const fresh = data.items.filter((item) => !seen.has(item.thread));
      older = data.older;
      hasOlder = data.has_older;
      total = data.total;
      loadingOlder = false;
      // Prepend rather than re-render, so unfolded replies stay open, and keep the message
      // that was on screen where it was. `overflow-anchor: none` on the body leaves this
      // correction as the only one.
      const before = body.scrollHeight;
      const nodes = itemNodes(fresh);
      const firstDay = feed.querySelector(".stream-day");
      const lastNew = fresh.length ? dayKey(fresh[fresh.length - 1].root.timestamp) : null;
      if (firstDay && firstDay.dataset.day === lastNew) firstDay.remove();
      feed.prepend(nodes);
      items = [...fresh, ...items];
      setChannels();
      pinImages(feed);
      if (hasOlder) {
        olderButton.disabled = false;
        olderButton.textContent = "Show older messages";
      } else {
        olderButton.parentElement.remove();
        olderButton = null;
      }
      renderHead();
      body.scrollTop += body.scrollHeight - before;
    } catch (err) {
      if (err.name === "AbortError") return;
      loadingOlder = false;
      if (olderButton) {
        olderButton.disabled = false;
        olderButton.textContent = "Show older messages";
      }
      toast(err.message, { kind: "error", actions: [{ label: "Retry", run: loadOlder }] });
    }
  }

  // Apply a write the app made ({add, remove}: tag -> message ids), +1 to apply and -1 to
  // undo, and re-render the messages it touched, keeping focus on the same control.
  function patch(changed, direction) {
    const owners = new Map(); // message id -> [[item, message object], ...]
    const own = (item, msg) => {
      if (!owners.has(msg.id)) owners.set(msg.id, []);
      owners.get(msg.id).push([item, msg]);
    };
    for (const item of items) {
      own(item, item.root);
      const thread = replies.get(item.thread);
      if (thread) for (const msg of thread.messages) own(item, msg);
    }
    const touched = new Set();
    const edit = (kind, sign) => {
      for (const [tag, ids] of Object.entries(changed[kind] || {})) {
        for (const id of ids) {
          for (const [item, msg] of owners.get(id) || []) {
            const adding = (kind === "add") === (sign > 0);
            const has = msg.tags.includes(tag);
            if (adding && !has) msg.tags.push(tag);
            if (!adding && has) msg.tags = msg.tags.filter((t) => t !== tag);
            touched.add(item);
          }
        }
      }
    };
    edit("add", direction);
    edit("remove", direction);
    if (!feed) return;
    for (const item of touched) {
      const thread = replies.get(item.thread);
      if (thread) item.unread_replies = thread.messages.slice(1).filter((m) => m.tags.includes("unread")).length;
      const old = feed.querySelector(`.stream-item[data-thread="${CSS.escape(item.thread)}"]`);
      if (!old) continue;
      const focusKey = old.contains(document.activeElement) ? document.activeElement.dataset.focusKey : null;
      const next = itemEl(item, old.classList.contains("is-continued"));
      old.replaceWith(next);
      if (focusKey) next.querySelector(`[data-focus-key="${CSS.escape(focusKey)}"]`)?.focus();
    }
  }

  function stop() {
    if (abort) abort.abort();
    abort = null;
  }

  render();
  return { el, load, patch, abort: stop };
}
