"""The notmuch index of a mailpack store, through the `mailpack` library.

The library runs in this process and asks the mailpackfs daemon, one connection per call.
The store is never held open directly: that would take its lock, and the daemon could not
start. The only write is `Search.tag`. Tag names and identifiers are validated before they
reach a query or a tag change.
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from typing import Any, TypeVar

import mailpack
from mailpack import CountOf, Mode, Search, Store

T = TypeVar("T")

OPEN_TIMEOUT = 10.0
READ_TIMEOUT = 60.0
# Longer than the 10 s the daemon itself waits for its database, so its own answer wins.
WRITE_TIMEOUT = 15.0

TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@:/=-]{0,63}$")
THREAD_RE = re.compile(r"^[0-9a-f]{1,32}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

# mailpack reports these as a plain IoFailure, told apart only by the text. Seen with
# mailpack 0.2.0-pre.8: check them again when the pinned version changes.
_LOCKED_TEXTS = ("locked",)
_CUT_TEXTS = ("os error 104", "os error 32", "failed to fill whole buffer")  # reset, pipe, EOF

UNCERTAIN = " The change may still be applied: reload to see the current tags."


class NotmuchError(Exception):
    """The mail index refused or failed a request."""


class DatabaseBusy(NotmuchError):
    """The mailpackfs daemon is away, stuck or busy. Trying again later can work."""


class BadQuery(NotmuchError):
    """The query or an argument is not valid."""


class NotFound(NotmuchError):
    """The thread, message or part does not exist."""


def validate_tag(tag: str) -> str:
    if not isinstance(tag, str) or not TAG_RE.match(tag):
        raise BadQuery(f"invalid tag name: {tag!r}")
    return tag


def thread_query(thread_id: str) -> str:
    if not isinstance(thread_id, str) or not THREAD_RE.match(thread_id):
        raise BadQuery("invalid thread id")
    return f"thread:{thread_id}"


def quote_term(value: str) -> str:
    """Quote a value with the Xapian boolean term rules (double quotes doubled)."""
    if not isinstance(value, str) or not value or _CONTROL_RE.search(value):
        raise BadQuery("invalid identifier")
    return '"' + value.replace('"', '""') + '"'


def message_query(message_id: str) -> str:
    return "id:" + quote_term(message_id)


def tag_query(tag: str) -> str:
    return "tag:" + quote_term(tag)


def _no_daemon() -> str:
    where = os.environ.get("XDG_RUNTIME_DIR") or "the store, as XDG_RUNTIME_DIR is not set"
    return (
        "The mailpackfs daemon of this store is not running. Start it with "
        f"`systemctl --user start mailpackfs`. (Its socket was looked for in {where}.)"
    )


def _translate(exc: Exception, write: bool) -> NotmuchError:
    """The error of this module for one of the library's."""
    text = str(exc)
    if isinstance(exc, (mailpack.Invalid, UnicodeEncodeError)):
        return BadQuery(text)
    if isinstance(exc, mailpack.DaemonUnavailable):
        return DatabaseBusy(_no_daemon())
    if isinstance(exc, mailpack.InUse):
        return DatabaseBusy(text)
    if isinstance(exc, mailpack.IoFailure):
        if any(t in text for t in _CUT_TEXTS):
            return DatabaseBusy(
                "The mailpackfs daemon stopped during the request." + (UNCERTAIN if write else "")
            )
        if any(t in text for t in _LOCKED_TEXTS):
            return DatabaseBusy(text)
    return NotmuchError(text)


# ------------------------------------------------- the library's results as notmuch JSON


def _headers(headers: mailpack.Headers) -> dict[str, str]:
    named = {
        "Subject": headers.subject,
        "From": headers.from_,
        "To": headers.to,
        "Cc": headers.cc,
        "Bcc": headers.bcc,
        "Reply-To": headers.reply_to,
        "Date": headers.date,
    }
    return {name: value for name, value in named.items() if value is not None}


def _part(part: mailpack.Part | mailpack.EmbeddedMessage) -> dict[str, Any]:
    if isinstance(part, mailpack.EmbeddedMessage):
        return {"headers": _headers(part.headers), "body": [_part(p) for p in part.body]}
    out = {f.name.replace("_", "-"): getattr(part, f.name) for f in fields(part)}
    if isinstance(part.content, list):
        out["content"] = [_part(p) for p in part.content]
    return {name: value for name, value in out.items() if value is not None}


def _message(message: mailpack.Message) -> dict[str, Any]:
    out = {
        "id": message.id,
        "match": message.matched,
        "excluded": message.excluded,
        "filename": message.filename,
        "timestamp": message.timestamp,
        "date_relative": message.date_relative,
        "tags": message.tags,
        "duplicate": message.duplicate,
        "headers": _headers(message.headers),
    }
    if message.body is not None:
        out["body"] = [_part(p) for p in message.body]
    return out


def _node(node: mailpack.ThreadNode) -> list:
    message = None if node.message is None else _message(node.message)
    return [message, [_node(reply) for reply in node.replies]]


def _summary(row: mailpack.ThreadSummary) -> dict[str, Any]:
    return {**{f.name: getattr(row, f.name) for f in fields(row)}, "query": list(row.query)}


@dataclass
class Notmuch:
    """`store` and `config` (the notmuch configuration the store was indexed with) default
    to those of this user. A `store` of its own needs its `config`."""

    store: str | None = None
    config: str | None = None
    read_timeout: float = READ_TIMEOUT
    write_timeout: float = WRITE_TIMEOUT
    # Writes have their own single slot, so a tag edit never waits behind a burst of reads
    # such as the tag counts.
    max_reads: int = 8
    _sem: asyncio.Semaphore = field(init=False, repr=False)
    _write_sem: asyncio.Semaphore = field(init=False, repr=False)
    _index: Search | None = field(default=None, init=False, repr=False)
    _opening: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def __post_init__(self) -> None:
        self._sem = asyncio.Semaphore(self.max_reads)
        self._write_sem = asyncio.Semaphore(1)

    # ------------------------------------------------------------------ core

    async def open(self, timeout: float = OPEN_TIMEOUT) -> None:
        """Reach the index now, to report a setup problem before serving anything. Opening
        alone does not find a wrong notmuch configuration: the first real call does."""
        try:
            await self._call(lambda index: index.revision(), timeout=timeout)
        except BadQuery as exc:
            raise NotmuchError(str(exc)) from exc

    def close(self) -> None:
        # Without the lock: a thread stuck in opening must not hold up the exit.
        index, self._index = self._index, None
        if index is not None:
            index.close()

    def _opened(self) -> Search:
        """The index handle, opened at the first use. It outlives restarts of the daemon."""
        with self._opening:
            if self._index is None:
                with Store.open(self.store) if self.store else Store.open_default() as store:
                    if store.mode is not Mode.CLIENT:
                        raise mailpack.DaemonUnavailable("the store opened directly")
                    # No mount points: the daemon uses its own.
                    self._index = store.search(self.config, {}) if self.config else store.search()
            return self._index

    def _forget(self, index: Search) -> None:
        with self._opening:
            if self._index is index:
                self._index = None
        index.close()

    async def _call(
        self, fn: Callable[[Search], T], *, timeout: float | None = None, write: bool = False
    ) -> T:
        """Run `fn` on the index in a thread, for at most `timeout` seconds, the wait for a
        slot included.

        A library call cannot be interrupted. When it takes too long the request gives up,
        but the slot stays taken until the call returns, so a stuck daemon cannot pile up
        threads. They are daemon threads, which do not hold up Ctrl+C as an executor's would.
        """
        if timeout is None:
            timeout = self.write_timeout if write else self.read_timeout
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        slots = self._write_sem if write else self._sem
        try:
            await asyncio.wait_for(slots.acquire(), timeout)
        except TimeoutError:
            text = "The mailpackfs daemon is still busy with earlier requests."
            raise DatabaseBusy(text + (" Nothing was changed." if write else "")) from None
        answer: asyncio.Future[T] = loop.create_future()

        def settle(value: Any, exc: BaseException | None) -> None:
            slots.release()
            if answer.done():
                return
            if exc is None:
                answer.set_result(value)
            else:
                answer.set_exception(exc)

        def work() -> None:
            value, error = None, None
            try:
                index = self._opened()
                try:
                    value = fn(index)
                except mailpack.InternalError:
                    self._forget(index)  # mailpack.h: do not use the handle again
                    raise
            except BaseException as exc:
                error = exc
            try:
                loop.call_soon_threadsafe(settle, value, error)
            except RuntimeError:
                pass  # the loop has closed, and its slots with it

        try:
            threading.Thread(target=work, name="mailpack", daemon=True).start()
        except RuntimeError:
            slots.release()
            raise
        try:
            return await asyncio.wait_for(answer, deadline - loop.time())
        except TimeoutError:
            text = "The mailpackfs daemon did not answer in time."
            raise DatabaseBusy(text + (UNCERTAIN if write else "")) from None
        except (mailpack.MailpackError, UnicodeEncodeError) as exc:
            raise _translate(exc, write) from exc

    # ------------------------------------------------------------------ reads

    async def search(self, query: str, offset: int = 0, limit: int = 50) -> list[dict]:
        return await self._call(
            lambda index: [_summary(r) for r in index.summaries(query, offset=offset, limit=limit)]
        )

    async def summary(self, query: str, sort: str, limit: int | None = None) -> list[dict]:
        """Thread summaries in `sort` order. A summary's `timestamp` is that of the thread's
        newest (newest-first) or oldest (oldest-first) *matching* message, and its `query`
        lists the ids of the matching, then the other, messages of the thread."""
        if sort not in ("newest-first", "oldest-first"):
            raise BadQuery("sort must be newest-first or oldest-first")
        oldest = sort == "oldest-first"
        return await self._call(
            lambda index: [
                _summary(r) for r in index.summaries(query, oldest_first=oldest, limit=limit)
            ]
        )

    async def _show(self, query: str, entire_thread: bool = True) -> list:
        return await self._call(
            lambda index: [
                [_node(node) for node in thread]
                for thread in index.show(query, entire_thread=entire_thread, include_html=True)
            ]
        )

    async def show_threads(self, thread_ids: list[str]) -> list:
        """The nested `show` structure of several whole threads in one call. The answer says
        nothing about which thread is which: map it back by message id."""
        if not thread_ids:
            return []
        return await self._show(" or ".join(thread_query(t) for t in thread_ids))

    async def count(self, query: str, unit: str = "messages") -> int:
        if unit not in ("messages", "threads"):
            raise BadQuery("unit must be messages or threads")
        of = CountOf.THREADS if unit == "threads" else CountOf.MESSAGES
        return await self._call(lambda index: index.count(query, of))

    async def tags(self) -> list[str]:
        return await self._call(lambda index: index.tags())

    async def unread_counts(self, tags: list[str]) -> dict[str, int]:
        async def one(tag: str) -> tuple[str, int]:
            n = await self.count(f"{tag_query(tag)} and tag:unread", "threads")
            return tag, n

        return dict(await asyncio.gather(*(one(t) for t in tags)))

    async def show_thread(self, thread_id: str) -> list:
        """The nested `show` structure of a whole thread, HTML parts included."""
        data = await self._show(thread_query(thread_id))
        if not data:
            raise NotFound("no such thread")
        return data

    async def show_message(self, message_id: str) -> dict:
        data = await self._show(message_query(message_id), entire_thread=False)
        for msg in iter_messages(data):
            return msg
        raise NotFound("no such message")

    async def get_part(self, message_id: str, part: int) -> bytes:
        if not isinstance(part, int) or part < 1:
            raise BadQuery("invalid part number")
        query = message_query(message_id)
        data = await self._call(lambda index: index.raw(query, part))
        if data is None:
            raise NotFound("no such part")
        return data

    # ----------------------------------------------------------------- writes

    async def _message_ids(self, query: str) -> list[str]:
        return await self._call(lambda index: index.message_ids(query))

    async def apply_tag_changes(
        self, scope: str, add: list[str], remove: list[str]
    ) -> dict[str, dict[str, list[str]]]:
        """Add and remove tags on every message matching `scope`.

        Returns the ids of the messages that actually changed, per tag, so a
        caller can undo exactly this change and nothing more.
        """
        add = [validate_tag(t) for t in dict.fromkeys(add)]
        remove = [validate_tag(t) for t in dict.fromkeys(remove)]
        if set(add) & set(remove):
            raise BadQuery("a tag cannot be added and removed in the same request")
        if not add and not remove:
            raise BadQuery("nothing to do")
        changed: dict[str, dict[str, list[str]]] = {"add": {}, "remove": {}}
        for tag in add:
            changed["add"][tag] = await self._message_ids(f"({scope}) and not {tag_query(tag)}")
        for tag in remove:
            changed["remove"][tag] = await self._message_ids(f"({scope}) and {tag_query(tag)}")
        entries = []
        for tag, ids in changed["add"].items():
            entries += [{"id": i, "add": [tag], "remove": []} for i in ids]
        for tag, ids in changed["remove"].items():
            entries += [{"id": i, "add": [], "remove": [tag]} for i in ids]
        await self.tag_batch(entries)
        return changed

    async def tag_batch(self, entries: list[dict]) -> None:
        """Apply `{id, add, remove}` entries with a single `Search.tag`."""
        changes = []
        for entry in entries:
            ops = [f"+{validate_tag(t)}" for t in entry.get("add", [])]
            ops += [f"-{validate_tag(t)}" for t in entry.get("remove", [])]
            if ops:
                changes.append((message_query(entry["id"]), ops))
        if changes:
            await self._call(lambda index: index.tag(changes), write=True)


def iter_messages(node):
    """Yield every message dict in the nested `show` structure."""
    if isinstance(node, dict):
        if "id" in node and "headers" in node:
            yield node
    elif isinstance(node, list):
        for child in node:
            yield from iter_messages(child)
