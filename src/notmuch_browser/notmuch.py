"""The notmuch index of a mailpack store, through the `mailpack` library.

The library runs in this process and asks the mailpackfs daemon. The store is never opened
directly: that would take its lock, and the daemon could not start. The only write is
`Search.tag`. Tag names and identifiers are validated before they reach a query or a tag
change.
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from typing import Any, TypeVar

import mailpack
from mailpack import CountOf, Search, Store

T = TypeVar("T")

OPEN_TIMEOUT = 10.0
READ_TIMEOUT = 60.0
# Longer than the 10 s the daemon itself waits for its database, so that its own answer
# arrives. Behind writes that were given up on, which the daemon still finishes, it may not.
WRITE_TIMEOUT = 15.0

TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@:/=-]{0,63}$")
THREAD_RE = re.compile(r"^[0-9a-f]{1,32}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")

UNCERTAIN = " The change may still be applied: reload to see the current tags."
UNCHANGED = " Nothing was changed."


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


def _translate(exc: Exception, write: bool, started: bool) -> NotmuchError:
    """The error of this module for one of the library's. `started`: the index was open, so
    a write may have reached the daemon."""
    outcome = "" if not write else UNCERTAIN if started else UNCHANGED
    if isinstance(exc, (mailpack.Invalid, UnicodeEncodeError)):
        return BadQuery(str(exc))
    if isinstance(exc, mailpack.DaemonUnavailable):
        return DatabaseBusy(_no_daemon() + (UNCHANGED if write else ""))
    if isinstance(exc, mailpack.ConnectionLost):
        return DatabaseBusy("The mailpackfs daemon stopped during the request." + outcome)
    if isinstance(exc, mailpack.Timeout):
        return DatabaseBusy("The mailpackfs daemon did not answer in time." + outcome)
    if isinstance(exc, (mailpack.Busy, mailpack.InUse)):
        return DatabaseBusy(str(exc))
    return NotmuchError(str(exc))


async def _in_thread(fn: Callable[[], T]) -> T:
    """Run `fn` in a daemon thread. `asyncio.to_thread` would do, but Python waits for its
    threads at exit, so a stuck mailpackfs daemon would hold up Ctrl+C."""
    loop = asyncio.get_running_loop()
    answer: asyncio.Future[T] = loop.create_future()

    def settle(value: Any, exc: BaseException | None) -> None:
        if answer.done():
            return  # cancelled
        if exc is None:
            answer.set_result(value)
        else:
            answer.set_exception(exc)

    def work() -> None:
        value, error = None, None
        try:
            value = fn()
        except BaseException as exc:
            error = exc
        try:
            loop.call_soon_threadsafe(settle, value, error)
        except RuntimeError:
            pass  # the loop has closed

    threading.Thread(target=work, name="mailpack", daemon=True).start()
    return await answer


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
    return {**asdict(row), "query": list(row.query)}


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
    _opening: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def __post_init__(self) -> None:
        self._sem = asyncio.Semaphore(self.max_reads)
        self._write_sem = asyncio.Semaphore(1)

    # ------------------------------------------------------------------ core

    async def open(self, timeout: float = OPEN_TIMEOUT) -> None:
        """Reach the index now, to report a setup problem before serving anything. Opening
        alone does not find a wrong notmuch configuration: the first real call does."""
        await self._call(lambda index: index.revision(), timeout=timeout)

    def _open_store(self, timeout: float) -> Store:
        if self.store is None:
            return Store.open_default(client_only=True, timeout=timeout)
        # Given a directory, the library reads the store's uuid with SQLite, and the 3.51.1 in
        # mailpack 0.2.0-pre.9 can deadlock when several threads do that (fixed in 3.51.2).
        if not self._opening.acquire(timeout=timeout):
            raise mailpack.Timeout("the store is still being opened")
        try:
            return Store.open(self.store, client_only=True, timeout=timeout)
        finally:
            self._opening.release()

    def _run(self, fn: Callable[[Search], T], timeout: float, write: bool) -> T:
        """Open the index, run `fn` on it and close it. Nothing is kept between calls: opening
        costs well under a millisecond, and only it can set the timeout."""
        started = False
        try:
            with self._open_store(timeout) as store:
                # No mount points: the daemon uses its own.
                with store.search(self.config, {}) if self.config else store.search() as index:
                    started = True
                    return fn(index)
        except (mailpack.MailpackError, UnicodeEncodeError) as exc:
            raise _translate(exc, write, started) from exc

    async def _call(
        self, fn: Callable[[Search], T], *, timeout: float | None = None, write: bool = False
    ) -> T:
        """Run `fn` on the index in a thread, once a slot is free. `timeout` limits the wait
        for the slot, then each step of the call.

        The daemon still finishes a request that was given up on: the slots bound the calls
        that wait for an answer, not its work.
        """
        if timeout is None:
            timeout = self.write_timeout if write else self.read_timeout
        slots = self._write_sem if write else self._sem
        try:
            await asyncio.wait_for(slots.acquire(), timeout)
        except TimeoutError:
            text = "The mailpackfs daemon is still busy with earlier requests."
            raise DatabaseBusy(text + (UNCHANGED if write else "")) from None
        try:
            return await _in_thread(lambda: self._run(fn, timeout, write))
        finally:
            slots.release()

    # ------------------------------------------------------------------ reads

    async def search(
        self, query: str, offset: int = 0, limit: int | None = None, *, oldest_first: bool = False
    ) -> list[dict]:
        """Thread summaries, newest first by default. A summary's `timestamp` is that of the
        thread's newest (or, with `oldest_first`, oldest) *matching* message, and its `query`
        lists the ids of the matching, then the other, messages of the thread."""
        return await self._call(
            lambda index: [
                _summary(r)
                for r in index.summaries(
                    query, oldest_first=oldest_first, offset=offset, limit=limit
                )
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
