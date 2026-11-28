"""The Slack mode: the queries web/src/scope.js builds, run against a corpus with Slack
messages, and the attachment fields the reader needs to show inline Slack images."""

import pytest

from notmuch_browser.app import create_app

from conftest import SLACK_MESSAGES, SLACK_THREADS, build_slack_messages


@pytest.fixture
def static_dir(tmp_path):
    root = tmp_path / "static"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>stub</title>")
    return root


@pytest.fixture
async def client(aiohttp_client, slack, nm, static_dir):
    return await aiohttp_client(create_app(nm, static_dir))


async def search(client, q):
    resp = await client.get("/api/search", params={"q": q, "limit": 50})
    assert resp.status == 200, await resp.text()
    return (await resp.json())["threads"]


def is_slack(thread):
    return "slack" in thread["tags"]


async def test_slack_messages_are_tagged_and_out_of_the_inbox(slack):
    assert int(slack.cli("count", "--", "tag:slack")) == SLACK_MESSAGES
    assert int(slack.cli("count", "--", "tag:slack and tag:inbox")) == 0
    assert int(slack.cli("count", "--output=threads", "--", "tag:slack")) == SLACK_THREADS


async def test_star_cannot_be_wrapped(slack):
    # Why scope.js replaces `*` instead of wrapping it: notmuch reads `*` as "all" only
    # as the whole query.
    assert int(slack.cli("count", "--", "(*) and not tag:slack")) == 0
    assert int(slack.cli("count", "--", "not tag:slack")) > 0


async def test_mail_mode_all_mail_keeps_every_mail_thread(client, slack):
    every = int(slack.cli("count", "--output=threads", "--", "*"))
    threads = await search(client, "not tag:slack")
    assert not any(is_slack(t) for t in threads)
    assert len(threads) == every - SLACK_THREADS


async def test_mail_mode_inbox_has_no_slack(client):
    threads = await search(client, "(tag:inbox) and not tag:slack")
    assert threads
    assert not any(is_slack(t) for t in threads)


async def test_slack_mode_shows_only_slack(client, slack):
    threads = await search(client, "tag:slack")
    resp = await client.get("/api/count", params={"q": "tag:slack", "unit": "threads"})
    assert (await resp.json())["count"] == SLACK_THREADS
    assert len(threads) == min(SLACK_THREADS, 50)
    assert all(is_slack(t) for t in threads)
    channel = await search(client, "(tag:slack/acme/general) and tag:slack")
    assert len(channel) == 2
    root_thread = next(t for t in channel if t["thread"] == slack.thread_of("slack-root@test"))
    assert root_thread["total"] == 3


async def test_inline_image_part_is_described_and_served(client, slack):
    thread_id = slack.thread_of("slack-root@test")
    resp = await client.get(f"/api/thread/{thread_id}")
    assert resp.status == 200
    root = next(m for m in (await resp.json())["messages"] if m["id"] == "slack-root@test")
    assert not root["text_is_empty"]
    [image] = root["attachments"]
    assert image["content_type"] == "image/png"
    assert image["disposition"] == "inline"
    assert image["filename"] == "plot.png"
    part = await client.get(f"/api/message/slack-root%40test/part/{image['part']}")
    assert part.status == 200
    assert part.content_type == "image/png"
    assert (await part.read()).startswith(b"\x89PNG")


async def test_unbalanced_query_could_escape_the_wrapper(slack):
    # Why scope.js sends a query with unbalanced parentheses unwrapped: wrapped, its stray
    # parenthesis closes the wrapper and the syntax error disappears.
    assert int(slack.cli("count", "--", "(foo AND () and not tag:slack")) == 0
    with pytest.raises(Exception):
        slack.cli("count", "--", "foo AND (")


# ---------------------------------------------------------------- the stream


async def stream(client, q, **params):
    resp = await client.get("/api/stream", params={"q": q, **params})
    assert resp.status == 200, await resp.text()
    return await resp.json()


def timestamp_of(message_id):
    from email.utils import parsedate_to_datetime

    msg = next(m for _c, m, _o in build_slack_messages() if m["Message-ID"] == f"<{message_id}>")
    return int(parsedate_to_datetime(msg["Date"]).timestamp())


async def test_stream_orders_a_channel_by_root_time(client, slack):
    data = await stream(client, "tag:slack/acme/general")
    roots = [item["root"]["id"] for item in data["items"]]
    # The root's thread has a reply later than the other post, and still comes first.
    assert roots == ["slack-root@test", "slack-post@test"]
    assert data["has_older"] is False
    assert data["total"] == 2
    first = data["items"][0]
    assert first["thread"] == slack.thread_of("slack-root@test")
    assert first["replies"] == 2
    assert first["reply_authors"] == [
        "Bob <bob@acme.slack.invalid>",
        "Erin <erin@acme.slack.invalid>",
    ]
    assert first["last_reply"] == timestamp_of("slack-late@test")
    assert first["unread_replies"] == 2
    assert data["items"][1]["replies"] == 0
    assert data["items"][1]["last_reply"] is None


async def test_stream_keeps_the_root_body_and_drops_reply_bodies(client):
    data = await stream(client, "tag:slack/acme/general")
    root = data["items"][0]["root"]
    assert root["text"].startswith("Notes from the weekly telecon")
    [image] = root["attachments"]
    assert image["disposition"] == "inline"
    assert image["content_type"] == "image/png"
    raw = str(data)
    assert "Thanks, the plot looks right" not in raw
    assert "Late to the party" not in raw


async def walk(client, q, limit):
    """Every page of a stream by its cursor, newest page first."""
    pages = [await stream(client, q, limit=limit)]
    while pages[-1]["older"]:
        older = pages[-1]["older"]
        pages.append(
            await stream(client, q, limit=limit, before=older["before"], exclude=",".join(older["exclude"]))
        )
        assert len(pages) < 200
    return pages


async def test_stream_pages_back_in_time(client):
    newest = await stream(client, "tag:slack", limit=50)
    assert len(newest["items"]) == 50
    assert newest["has_older"] is True
    assert newest["total"] == SLACK_THREADS
    assert newest["items"][-1]["root"]["id"] == "slack-post@test"
    pages = await walk(client, "tag:slack", 50)
    assert [len(p["items"]) for p in pages] == [50, SLACK_THREADS - 50]
    assert pages[-1]["has_older"] is False and pages[-1]["older"] is None
    for page in pages:
        times = [item["root"]["timestamp"] for item in page["items"]]
        assert times == sorted(times)
    assert pages[1]["items"][-1]["root"]["timestamp"] <= pages[0]["items"][0]["root"]["timestamp"]


@pytest.mark.parametrize("q", ["tag:slack", "tag:slack and tag:unread", "tag:slack/acme/general", "*"])
@pytest.mark.parametrize("limit", [1, 7, 50])
async def test_stream_cursor_walks_notmuch_order_exactly(client, slack, q, limit):
    # The cursor must give exactly the threads, in exactly the order, of notmuch's own
    # oldest-first thread order, which the offset paging used.
    import json

    expected = [row["thread"] for row in json.loads(slack.cli("search", "--format=json", "--output=summary", "--sort=oldest-first", "--", q))]
    pages = await walk(client, q, limit)
    got = [item["thread"] for page in reversed(pages) for item in sorted(page["items"], key=lambda i: expected.index(i["thread"]))]
    assert got == expected


async def test_stream_cursor_handles_threads_in_the_same_second(client, slack):
    # More threads at one second than a page holds: the cursor excludes the ones shown.
    from email.utils import format_datetime
    from datetime import datetime, timezone

    folder = slack.mail / "Slack" / "acme" / "ties"
    for sub in ("cur", "new", "tmp"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    for n in range(5):
        msg = build_slack_messages()[0][1]
        del msg["Message-ID"], msg["Date"], msg["Subject"]
        msg["Message-ID"] = f"<tie{n}@test>"
        msg["Subject"] = f"[#ties] Tie {n}"
        msg["Date"] = format_datetime(datetime(2026, 3, 1, tzinfo=timezone.utc))
        (folder / "new" / f"tie-{n}").write_bytes(msg.as_bytes())
    slack.cli("new")
    slack.cli("tag", "+slack", "+slack/acme/ties", "--", "path:Slack/acme/ties/**")
    pages = await walk(client, "tag:slack/acme/ties", 2)
    ids = [item["root"]["id"] for page in pages for item in page["items"]]
    assert sorted(ids) == [f"tie{n}@test" for n in range(5)]
    assert [len(p["items"]) for p in pages] == [2, 2, 1]


async def test_stream_rejects_an_unbalanced_query(client):
    resp = await client.get("/api/stream", params={"q": "tag:slack) or (tag:inbox"})
    assert resp.status == 400


@pytest.mark.parametrize("params", [{"before": "-1"}, {"limit": "0"}, {"limit": "51"}, {"before": "x"}, {"exclude": "zz"}])
async def test_stream_rejects_bad_paging(client, params):
    resp = await client.get("/api/stream", params={"q": "tag:slack", **params})
    assert resp.status == 400


async def test_stream_keeps_the_host_check(client):
    resp = await client.get("/api/stream", params={"q": "tag:slack"}, headers={"Host": "evil.example"})
    assert resp.status == 403
