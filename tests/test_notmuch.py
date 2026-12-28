import asyncio
import json
import threading
import time

import mailpack
import pytest

from notmuch_browser.__main__ import main
from notmuch_browser.notmuch import (
    WRITE_TIMEOUT,
    BadQuery,
    DatabaseBusy,
    NotFound,
    Notmuch,
    NotmuchError,
    iter_messages,
    message_query,
    quote_term,
    thread_query,
    validate_tag,
)


async def test_open_finds_the_default_store(corpus):
    # `corpus` points the environment of this process at the scratch store.
    nm = Notmuch()
    await nm.open()
    assert await nm.count("*") == 23


async def test_count_units(nm, corpus):
    messages = await nm.count("*")
    threads = await nm.count("*", "threads")
    assert messages == 23
    assert threads < messages
    assert messages == int(corpus.cli("count", "--", "*"))


async def test_count_rejects_bad_unit(nm):
    with pytest.raises(BadQuery):
        await nm.count("*", "bytes")


async def test_search_pages_and_order(nm):
    first = await nm.search("*", 0, 4)
    second = await nm.search("*", 4, 4)
    assert len(first) == 4 and len(second) == 4
    assert {t["thread"] for t in first}.isdisjoint({t["thread"] for t in second})
    stamps = [t["timestamp"] for t in first]
    assert stamps == sorted(stamps, reverse=True)


@pytest.mark.parametrize("query", ["--format=text", "--limit=1", "", "from:/ali.*/", "subject:gree*"])
async def test_search_refuses_what_the_index_does_not_support(nm, query):
    with pytest.raises(BadQuery):
        await nm.search(query, 0, 5)


async def test_bad_query_is_reported(nm):
    with pytest.raises(BadQuery):
        await nm.search("foo AND (", 0, 5)
    with pytest.raises(BadQuery):
        await nm.search("date:garbage..", 0, 5)


async def test_tags_and_unread_counts(nm):
    tags = await nm.tags()
    assert {"inbox", "unread", "flagged"} <= set(tags)
    counts = await nm.unread_counts(["inbox", "flagged"])
    assert counts["inbox"] > 0
    assert counts["flagged"] == 0


async def test_show_thread_and_parts(nm, corpus):
    tid = corpus.thread_of("attach@test")
    data = await nm.show_thread(tid)
    [msg] = list(iter_messages(data))
    assert msg["id"] == "attach@test"
    names = []

    def walk(parts):
        for p in parts:
            names.append(p.get("filename"))
            if isinstance(p.get("content"), list):
                walk(p["content"])

    walk(msg["body"])
    assert "report.pdf" in names
    raw = await nm.get_part("attach@test", 3)
    assert raw.startswith(b"%PDF")


async def test_show_missing_thread(nm):
    with pytest.raises(NotFound):
        await nm.show_thread("deadbeef")


async def test_show_long_thread_is_nested(nm, corpus):
    data = await nm.show_thread(corpus.thread_of("long0@test"))
    assert len(list(iter_messages(data))) == 12


def test_validators():
    for good in ("inbox", "x.y", "a-b", "p:q", "A_1"):
        assert validate_tag(good) == good
    for bad in ("-x", "+x", "", "a b", "a\nb", 'a"b', "x" * 65, None):
        with pytest.raises(BadQuery):
            validate_tag(bad)
    with pytest.raises(BadQuery):
        thread_query("abc; rm -rf")
    with pytest.raises(BadQuery):
        quote_term("a\nb")
    assert message_query('we"ird id') == 'id:"we""ird id"'


async def test_apply_tag_changes_reports_only_changed_ids(nm, corpus):
    tid = corpus.thread_of("mixed0@test")
    changed = await nm.apply_tag_changes(f"thread:{tid}", ["flagged"], [])
    # mixed1 was already flagged, so only the other two changed.
    assert sorted(changed["add"]["flagged"]) == ["mixed0@test", "mixed2@test"]
    for i in range(3):
        assert "flagged" in corpus.tags_of(f"mixed{i}@test")


async def test_undo_restores_exact_state(nm, corpus):
    tid = corpus.thread_of("mixed0@test")
    changed = await nm.apply_tag_changes(f"thread:{tid}", ["flagged"], [])
    undo = [
        {"id": i, "add": [], "remove": [tag]} for tag, ids in changed["add"].items() for i in ids
    ]
    await nm.tag_batch(undo)
    assert "flagged" not in corpus.tags_of("mixed0@test")
    assert "flagged" in corpus.tags_of("mixed1@test")
    assert "flagged" not in corpus.tags_of("mixed2@test")


async def test_tag_rejects_conflicting_and_empty(nm):
    with pytest.raises(BadQuery):
        await nm.apply_tag_changes("*", ["x"], ["x"])
    with pytest.raises(BadQuery):
        await nm.apply_tag_changes("*", [], [])
    with pytest.raises(BadQuery):
        await nm.apply_tag_changes("*", ["-evil"], [])


async def test_flag_sync_renames_maildir_file(nm, corpus):
    [before] = corpus.files_of("plain1@test")
    assert before.endswith(":2,")
    await nm.apply_tag_changes('id:"plain1@test"', ["flagged"], [])
    assert corpus.files_of("plain1@test") == [before + "F"]


# ------------------------------------------------------ the daemon away or stuck


def change(tag):
    return [{"id": "plain1@test", "add": [tag], "remove": []}]


async def test_no_daemon_is_refused_without_locking_the_store(nm, corpus):
    corpus.stop()
    lock = corpus.store / "lock"
    lock.unlink()
    with pytest.raises(DatabaseBusy, match="not running"):
        await nm.open()
    with pytest.raises(DatabaseBusy, match="not running.*Nothing was changed"):
        await nm.tag_batch(change("x"))
    # A direct open would have made it again.
    assert not lock.exists()
    with corpus.opened() as store:
        assert store.mode is mailpack.Mode.DIRECT


async def test_main_reports_a_missing_daemon(corpus, capsys):
    corpus.stop()
    args = ["--store", str(corpus.store), "--notmuch-config", str(corpus.config), "--no-browser"]
    assert await asyncio.to_thread(main, args) == 1
    assert "systemctl --user start mailpackfs" in capsys.readouterr().err


async def test_open_reports_another_notmuch_config(corpus, tmp_path):
    other = tmp_path / "other-config"
    other.write_text(corpus.config.read_text())
    nm = Notmuch(store=str(corpus.store), config=str(other))
    with pytest.raises(NotmuchError, match="follows the notmuch config"):
        await nm.open()


async def test_open_gives_up_on_a_paused_daemon(nm, corpus):
    corpus.pause()
    start = time.monotonic()
    with pytest.raises(DatabaseBusy, match="in time"):
        await nm.open(timeout=0.3)
    assert time.monotonic() - start < 2


async def test_a_stopped_daemon_is_busy_and_its_return_is_noticed(nm, corpus):
    await nm.open()
    corpus.stop()
    with pytest.raises(DatabaseBusy, match="not running"):
        await nm.count("*")
    corpus.start()
    assert await nm.count("*") == 23


async def test_a_write_given_up_on_can_still_land_and_says_so(nm, corpus):
    nm.write_timeout = 0.5
    with corpus.locked():
        start = time.monotonic()
        with pytest.raises(DatabaseBusy, match="in time.*may still be applied"):
            await nm.tag_batch(change("late"))
        assert time.monotonic() - start < 2
        assert "late" not in corpus.tags_of("plain1@test")
        # The slot is free again, and reads go on.
        assert not nm._write_sem.locked()
        assert await nm.count("*") == 23
    corpus.wait_for_tag("plain1@test", "late")


async def test_a_write_to_a_paused_daemon_changes_nothing_and_says_so(nm, corpus):
    nm.write_timeout = 0.3
    corpus.pause()
    with pytest.raises(DatabaseBusy, match="in time.*Nothing was changed"):
        await nm.tag_batch(change("never"))
    corpus.resume()
    nm.write_timeout = 5.0
    await nm.tag_batch(change("after"))
    tags = corpus.tags_of("plain1@test")
    assert "after" in tags and "never" not in tags


async def test_a_write_waits_for_the_one_before_it(nm, corpus):
    nm.write_timeout = 0.3
    await nm._write_sem.acquire()
    with pytest.raises(DatabaseBusy, match="earlier requests.*Nothing was changed"):
        await nm.tag_batch(change("never"))
    nm._write_sem.release()
    assert "never" not in corpus.tags_of("plain1@test")


async def test_parallel_calls_do_not_deadlock(nm):
    # Each call opens the store, which reads its index with SQLite. The one in mailpack before
    # 0.2.0-pre.10 could deadlock there.
    nm.read_timeout = 10.0
    for _ in range(100):
        calls = asyncio.gather(*(nm.count("*") for _ in range(nm.max_reads)))
        counts = await asyncio.wait_for(calls, 30)
        assert set(counts) == {23}


async def test_a_locked_index_is_busy(nm, corpus):
    nm.write_timeout = WRITE_TIMEOUT  # the daemon gives up after 10 s, before this
    with corpus.locked():
        with pytest.raises(DatabaseBusy, match="locked"):
            await nm.tag_batch(change("never"))
    assert "never" not in corpus.tags_of("plain1@test")


async def test_a_daemon_killed_during_a_read_is_busy(nm, corpus):
    corpus.pause()
    call = asyncio.ensure_future(nm.count("*"))
    await asyncio.sleep(0.3)
    corpus.kill()
    with pytest.raises(DatabaseBusy, match="stopped during") as caught:
        await call
    assert "applied" not in str(caught.value) and "changed" not in str(caught.value)


async def test_a_daemon_killed_during_a_write_is_busy(nm, corpus):
    with corpus.locked():
        call = asyncio.ensure_future(nm.tag_batch(change("x")))
        await asyncio.sleep(0.5)
        corpus.kill()
        with pytest.raises(DatabaseBusy, match="stopped during.*may still be applied"):
            await call


def test_a_call_that_outlives_its_event_loop_ends_quietly(nm, corpus, monkeypatch):
    failures = []
    monkeypatch.setattr(threading, "excepthook", failures.append)
    nm.read_timeout = 1.0
    corpus.pause()

    async def cancelled():
        call = asyncio.ensure_future(nm.count("*"))
        await asyncio.sleep(0.2)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call

    asyncio.run(cancelled())
    [stuck] = [t for t in threading.enumerate() if t.name == "mailpack"]
    stuck.join(5)
    assert not stuck.is_alive() and not failures


# ------------------------------------------------------ the shape of the results


async def test_results_have_the_shape_of_notmuch_json(nm, corpus, raw8bit):
    def oracle(*args):
        return json.loads(corpus.cli(*args))

    summaries = await nm.search("*")
    assert len(summaries) > 5
    assert summaries == oracle("search", "--format=json", "--", "*")
    for row in summaries:
        want = oracle(
            "show", "--format=json", "--entire-thread=true", "--include-html", "--", f"thread:{row['thread']}"
        )
        for message in iter_messages(want):
            assert message.pop("crypto") == {}  # the one key the library leaves out
        assert await nm.show_thread(row["thread"]) == want


async def test_show_thread_with_raw_8bit_body(nm, raw8bit):
    data = await nm.show_thread(raw8bit)
    (msg,) = iter_messages(data)
    parts = msg["body"][0]["content"]
    plain = next(p for p in parts if p["content-type"] == "text/plain")
    assert "Café “cité”" in plain["content"]


async def test_a_write_does_not_wait_behind_reads(nm, corpus):
    # Writes have their own slot: with every read slot held, a tag edit still runs.
    for _ in range(nm.max_reads):
        await nm._sem.acquire()
    try:
        await asyncio.wait_for(
            nm.tag_batch([{"id": "plain1@test", "add": ["lane"], "remove": []}]), timeout=10
        )
    finally:
        for _ in range(nm.max_reads):
            nm._sem.release()
    assert "lane" in corpus.tags_of("plain1@test")
