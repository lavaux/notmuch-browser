"""Pages of the Slack stream, selected by a cursor on time instead of an offset.

A thread's place in the stream is its *key*: the time of its oldest matching message (the
root, for a channel). A page is the `limit` threads with the largest keys at or before the
cursor. Offsets made notmuch build every skipped thread, so the newest page, the one the
stream opens on, was the slowest; a cursor costs the same at any depth, and does not skip
threads when an earlier page changes under it.

Selection, without building every thread:
  probe: the K threads whose newest matching message is newest (newest-first, no offset).
  keys:  the oldest-first summaries of those K threads.
Every thread outside the probe has all its matching messages at or before n_K, the newest
matching message of the probe's last thread, so its key is at most n_K. Probe threads with
a key above n_K therefore are the threads with the largest keys, exactly. When there are
fewer than `limit` of them, K grows and the probe runs again.
"""

from __future__ import annotations

import re
from typing import Any

from . import render
from .notmuch import BadQuery, Notmuch, thread_query

# A summary's `query` field: space separated `id:` terms, quoted Xapian style when needed.
_ID_TERM = re.compile(r'id:("(?:[^"]|"")*"|\S+)')
MAX_PROBE_ROUNDS = 4


def balanced(query: str) -> bool:
    """Whether the query can sit inside parentheses without escaping them (scope.js)."""
    depth = 0
    quoted = False
    for c in query:
        if c == '"':
            quoted = not quoted
        elif quoted:
            continue
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0 and not quoted


def conj(query: str, *terms: str) -> str:
    """`query and term and ...`. notmuch reads `*` as every message only as the whole query,
    so `*` is dropped rather than wrapped."""
    query = query.strip()
    parts = [] if query in ("", "*") else [f"({query})"]
    parts.extend(terms)
    return " and ".join(parts) if parts else "*"


def message_ids(summary_row: dict) -> list[str]:
    out = []
    for group in summary_row.get("query") or []:
        for match in _ID_TERM.finditer(group or ""):
            term = match.group(1)
            if term.startswith('"'):
                term = term[1:-1].replace('""', '"')
            out.append(term)
    return out


def _first_message_id(node: Any) -> str | None:
    """The id of the first message in one thread of nested `show` output."""
    if isinstance(node, dict):
        return node.get("id")
    if isinstance(node, list):
        for item in node:
            found = _first_message_id(item)
            if found:
                return found
    return None


async def page(
    nm: Notmuch, query: str, before: int | None, exclude: list[str], limit: int
) -> dict[str, Any]:
    if not balanced(query):
        raise BadQuery("the query has unbalanced parentheses or quotes")
    terms = []
    if before is not None:
        terms.append(f"date:..@{int(before)}")
    if exclude:
        terms.append("not (" + " or ".join(thread_query(t) for t in exclude) + ")")
    base = conj(query, *terms)

    # Twice the page: in a channel whose threads get late replies, the probe's last thread
    # often bounds out part of a probe of exactly `limit`, and a second round costs more.
    k: int | None = 2 * limit
    for round_ in range(MAX_PROBE_ROUNDS):
        if round_ == MAX_PROBE_ROUNDS - 1:
            k = None  # the last round takes every thread, so it always ends exact
        probe = await nm.summary(base, "newest-first", k)
        exhausted = k is None or len(probe) < k
        ids = [row["thread"] for row in probe]
        keyed = []
        if ids:
            only = "(" + " or ".join(map(thread_query, ids)) + ")"
            keyed = await nm.summary(base if k is None else conj(base, only), "oldest-first")
        bound = None if exhausted else probe[-1]["timestamp"]
        eligible = [row for row in keyed if bound is None or row["timestamp"] > bound]
        if len(eligible) >= limit or exhausted:
            break
        k *= 4
    chosen = eligible[-limit:]
    has_older = len(eligible) > len(chosen) or not exhausted

    by_message = {}
    for row in chosen:
        for mid in message_ids(row):
            by_message[mid] = row["thread"]
    shown = await nm.show_threads([row["thread"] for row in chosen])
    nested_by_thread = {}
    for thread in shown:
        thread_id = by_message.get(_first_message_id(thread))
        if thread_id:
            nested_by_thread[thread_id] = [thread]
    items = []
    for row in chosen:
        nested = nested_by_thread.get(row["thread"])
        # A thread can change or vanish if `notmuch new` runs between search and show.
        item = render.stream_item(row["thread"], nested) if nested else None
        if item:
            items.append(item)
    items.sort(key=lambda item: item["root"]["timestamp"] or 0)

    older = None
    if has_older and chosen:
        key = chosen[0]["timestamp"]
        at_key = [row["thread"] for row in chosen if row["timestamp"] == key]
        # Many threads in one second: keep excluding the ones already shown at that second.
        older = {"before": key, "exclude": at_key + (exclude if key == before else [])}
    return {"items": items, "has_older": has_older, "older": older}
