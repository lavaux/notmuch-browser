"""The Slack mode: the queries web/src/scope.js builds, run against a corpus with Slack
messages, and the attachment fields the reader needs to show inline Slack images."""

import pytest

from notmuch_browser.app import create_app

from conftest import SLACK_MESSAGES, SLACK_THREADS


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


async def test_slack_mode_shows_only_slack(client):
    threads = await search(client, "tag:slack")
    assert len(threads) == SLACK_THREADS
    assert all(is_slack(t) for t in threads)
    channel = await search(client, "(tag:slack/acme/general) and tag:slack")
    assert len(channel) == 1
    assert channel[0]["total"] == 2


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
