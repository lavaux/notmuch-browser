"""Throwaway mailpack store for the tests. The real store is never touched."""

from __future__ import annotations

import base64
import subprocess
import time
from collections.abc import Iterator
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path

import mailpack
import pytest

from notmuch_browser.notmuch import Notmuch

from scratch_store import CLEARED, ScratchStore, isolated

# A 1x1 transparent PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)

HOSTILE_HTML = """\
<html><head><style>body{background:url(http://evil.example/x.png)}</style></head>
<body onload="alert(1)">
<p>Hello <b>world</b></p>
<script>alert('xss')</script>
<img src="http://evil.example/pixel.gif">
<img src="//evil.example/proto.gif">
<img src="x" onerror="alert(2)">
<a href="javascript:alert(3)">js link</a>
<a href="https://example.org/ok">good link</a>
<form action="http://evil.example"><input name="q"></form>
</body></html>
"""


def pytest_report_header() -> str:
    daemon = subprocess.run(["mailpackfs", "--version"], capture_output=True, text=True).stdout
    return f"mailpack library {mailpack.library_version()}, daemon {daemon.strip()}"


class Corpus(ScratchStore):
    def thread_of(self, message_id: str) -> str:
        out = self.cli("search", "--output=threads", "--", f'id:"{message_id}"')
        return out.strip().removeprefix("thread:")

    def tags_of(self, message_id: str) -> list[str]:
        out = self.cli("search", "--output=tags", "--", f'id:"{message_id}"')
        return out.split()

    def wait_for_tag(self, message_id: str, tag: str) -> None:
        """Wait for a write that the app has given up on."""
        deadline = time.monotonic() + 10
        while tag not in self.tags_of(message_id):
            assert time.monotonic() < deadline, f"{tag} never came"
            time.sleep(0.02)

    def files_of(self, message_id: str) -> list[str]:
        out = self.cli("search", "--output=files", "--", f'id:"{message_id}"')
        return [Path(line).name for line in out.splitlines()]


def _base(msg_id: str, subject: str, n: int, sender="alice@example.org", reply_to=None):
    msg = EmailMessage()
    msg["From"] = f"Sender <{sender}>"
    msg["To"] = "Guilhem <me@example.org>"
    msg["Subject"] = subject
    msg["Message-ID"] = f"<{msg_id}>"
    msg["Date"] = format_datetime(datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=n))
    if reply_to:
        msg["In-Reply-To"] = f"<{reply_to}>"
        msg["References"] = f"<{reply_to}>"
    return msg


def build_messages() -> list[tuple[EmailMessage, str]]:
    """Return (message, maildir flags) pairs. Flag S marks a message as already read."""
    out: list[tuple[EmailMessage, str]] = []

    m = _base("plain1@test", "Plain greeting", 1)
    m.set_content("Hello,\n\nthis is plain text. Visit https://example.org today.\n")
    out.append((m, ""))

    m = _base("plain1-reply@test", "Re: Plain greeting", 2, "bob@example.org", "plain1@test")
    m.set_content("Thanks, got it.\n")
    out.append((m, "S"))

    m = _base("alt@test", "Alternative body", 3)
    m.set_content("Plain version of the alternative message.\n")
    m.add_alternative("<p>HTML <i>version</i> of the alternative message.</p>", subtype="html")
    out.append((m, ""))

    m = _base("hostile@test", "Hostile HTML only", 4, "mallory@example.org")
    m.set_content(HOSTILE_HTML, subtype="html")
    out.append((m, ""))

    m = _base("attach@test", "Has an attachment", 5)
    m.set_content("Please find the report attached.\n")
    m.add_attachment(
        b"%PDF-1.4 fake report bytes\n", maintype="application", subtype="pdf", filename="report.pdf"
    )
    out.append((m, ""))

    m = _base("cid@test", "Inline image", 6)
    m.set_content("Plain fallback.\n")
    m.add_alternative(
        '<p>Logo: <img src="cid:logo@test"> and remote <img src="https://evil.example/t.gif"></p>',
        subtype="html",
    )
    html_part = m.get_payload()[1]
    html_part.add_related(PNG, maintype="image", subtype="png", cid="<logo@test>", filename="logo.png")
    out.append((m, ""))

    m = _base("latin1@test", "Café latin1", 7)
    m.set_content("Café crème et à la carte.\n", charset="iso-8859-1", cte="8bit")
    out.append((m, "S"))

    m = _base("odd/id+x@test", "Odd message id", 8)
    m.set_content("The Message-ID of this message contains a slash and a plus sign.\n")
    out.append((m, "S"))

    prev = None
    for i in range(12):
        mid = f"long{i}@test"
        m = _base(mid, "Long thread" if i == 0 else "Re: Long thread", 10 + i, reply_to=prev)
        m.set_content(f"Message number {i} of a long thread.\n")
        out.append((m, "S" if i % 2 else ""))
        prev = mid

    # A thread whose messages start with different tag sets, see the `mixed` tests.
    prev = None
    for i in range(3):
        mid = f"mixed{i}@test"
        m = _base(mid, "Mixed tags" if i == 0 else "Re: Mixed tags", 40 + i, reply_to=prev)
        m.set_content(f"Mixed thread message {i}.\n")
        out.append((m, "S"))
        prev = mid
    return out


def message_files() -> dict[str, bytes]:
    """The messages of `build_messages()` by their path under the mail root."""
    return {
        f"cur/{1700000000 + n}.{n}.test:2,{flags}": msg.as_bytes()
        for n, (msg, flags) in enumerate(build_messages())
    }


@pytest.fixture(autouse=True)
def never_the_real_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The library in this process finds no store, daemon or configuration of this user."""
    for name in CLEARED:
        monkeypatch.delenv(name, raising=False)
    for name, value in isolated(tmp_path, tmp_path).items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def corpus(
    tmp_path: Path, never_the_real_store: None, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Corpus]:
    c = Corpus(tmp_path)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(c.runtime))
    try:
        c.create()
        c.put(message_files())
        c.start()
        with c.opened() as store:
            assert store.mode is mailpack.Mode.CLIENT
        # `mixed1` starts flagged, the others do not.
        c.cli("tag", "+flagged", "--", 'id:"mixed1@test"')
        yield c
    finally:
        c.close()


@pytest.fixture
def nm(corpus: Corpus) -> Notmuch:
    return Notmuch(store=str(corpus.store), config=str(corpus.config), write_timeout=3.0)


# A multipart message whose text parts declare no charset and carry raw Latin-1
# and Windows-1252 bytes. They must reach the UI as text. Kept out of `build_messages()` so the corpus
# counts stay fixed.
RAW_8BIT = (
    b"From: Sender <alice@example.org>\r\n"
    b"To: Guilhem <me@example.org>\r\n"
    b"Subject: Raw 8bit body\r\n"
    b"Message-ID: <raw8bit@test>\r\n"
    b"Date: Thu, 01 Jan 2026 12:00:00 +0000\r\n"
    b"MIME-Version: 1.0\r\n"
    b'Content-Type: multipart/alternative; boundary="b8"\r\n'
    b"\r\n"
    b"--b8\r\n"
    b"Content-Type: text/plain\r\n"
    b"Content-Transfer-Encoding: 8bit\r\n"
    b"\r\n"
    b"Caf\xe9 \x93cit\xe9\x94\r\n"
    b"--b8\r\n"
    b"Content-Type: text/html\r\n"
    b"Content-Transfer-Encoding: 8bit\r\n"
    b"\r\n"
    b"<p>Caf\xe9</p>\r\n"
    b"--b8--\r\n"
)


@pytest.fixture
def raw8bit(corpus: Corpus) -> str:
    """Add the RAW_8BIT message as read mail and return its thread id."""
    corpus.put({"cur/1800000000.raw8bit.test:2,S": RAW_8BIT})
    return corpus.thread_of("raw8bit@test")


# Slack messages shaped like slack2notmuch's output (a Slack thread with an inline image
# and two replies, a second #general post, a DM, a group DM, and an older #random channel long enough
# to need a second page). Hand-written so this repo does not depend on the exporter's.
# Kept out of `build_messages()` so the corpus counts stay fixed: `add_slack` puts them
# in their own Maildir folder and tags them the way slack2notmuch does.
SLACK_RANDOM = 55
SLACK_THREADS = 4 + SLACK_RANDOM
SLACK_MESSAGES = 6 + SLACK_RANDOM


def _slack(msg_id: str, channel: str, subject: str, n: int, sender: str, reply_to=None):
    msg = EmailMessage()
    msg["From"] = f"{sender.title()} <{sender}@acme.slack.invalid>"
    msg["To"] = f'"#{channel}" <{channel}@acme.slack.invalid>'
    msg["Subject"] = subject
    msg["Message-ID"] = f"<{msg_id}>"
    msg["Date"] = format_datetime(datetime(2026, 2, 1, tzinfo=timezone.utc) + timedelta(minutes=n))
    msg["X-Slack-Workspace"] = "T0ACME"
    msg["X-Slack-Channel"] = channel.upper()
    if reply_to:
        msg["In-Reply-To"] = f"<{reply_to}>"
        msg["References"] = f"<{reply_to}>"
    return msg


def build_slack_messages() -> list[tuple[str, EmailMessage, list[str]]]:
    """Return (channel folder, message, extra tag operations) triples."""
    root = _slack("slack-root@test", "general", "[#general] Weekly telecon notes", 1, "alice")
    root.set_content("Notes from the weekly telecon, plot attached.\n")
    root.add_attachment(
        PNG, maintype="image", subtype="png", filename="plot.png", disposition="inline", cid="<plot@test>"
    )
    reply = _slack(
        "slack-reply@test", "general", "Re: [#general] Weekly telecon notes", 2, "bob", "slack-root@test"
    )
    reply.set_content("Thanks, the plot looks right.\n")
    # Read, so the channel's unread thread count stays at one.
    post = _slack("slack-post@test", "general", "[#general] :coffee: Coffee machine fixed", 4, "dave")
    # Shortcodes as Slack writes them: a standard emoji, one with a skin tone, a workspace's
    # own, and a time that only looks like one.
    post.set_content(
        "The coffee machine works again :coffee: :+1::skin-tone-3: :zoom: since 10:30:45,"
        " see https://example.org/a:b:c\n"
    )
    dm = _slack("slack-dm@test", "d0dm", "[#d0dm] Lunch tomorrow", 3, "carol")
    dm.set_content("Lunch tomorrow at noon?\n")
    # A group DM: Slack names it after its people's handles
    group = _slack("slack-group@test", "mpdm-carol--me--zoe-1", "[#mpdm-carol--me--zoe-1] Poster draft", -1, "zoe")
    group.set_content("Poster draft attached.\n")
    # Later than every other Slack message: the thread still sits at its root's time.
    late = _slack(
        "slack-late@test", "general", "Re: [#general] Weekly telecon notes", 30, "erin", "slack-root@test"
    )
    late.set_content("Late to the party: agreed on the plot.\n")
    out = [
        ("general", root, []),
        ("general", reply, []),
        ("general", post, ["-unread"]),
        ("d0dm", dm, ["+slack/dm"]),
        ("mpdm-carol--me--zoe-1", group, ["+slack/dm", "-unread"]),
        ("general", late, []),
    ]
    # Older than #general, read, and enough of them for a second stream page.
    for i in range(SLACK_RANDOM):
        msg = _slack(f"slack-random{i}@test", "random", f"[#random] Random note {i}", -100 + i, "frank")
        msg.set_content(f"Random note number {i}.\n")
        out.append(("random", msg, []))
    return out


def add_slack(store: ScratchStore) -> None:
    """Deliver the Slack messages under Slack/acme/<channel>/ and tag them."""
    messages = build_slack_messages()
    channels = sorted({channel for channel, _msg, _ops in messages})
    store.put(
        {
            f"Slack/acme/{channel}/new/slack-{n}": msg.as_bytes()
            for n, (channel, msg, _ops) in enumerate(messages)
        }
    )
    # One call per channel rather than one per message: the fixture has dozens.
    for channel in channels:
        tags = ["slack", "slack/acme", f"slack/acme/{channel}"]
        store.cli("tag", *[f"+{t}" for t in tags], "-inbox", "--", f"path:Slack/acme/{channel}/**")
    store.cli("tag", "-unread", "--", "path:Slack/acme/random/**")
    for _channel, msg, ops in messages:
        if ops:
            store.cli("tag", *ops, "--", f'id:"{msg["Message-ID"].strip("<>")}"')


@pytest.fixture
def slack(corpus: Corpus) -> Corpus:
    """The corpus plus the Slack messages."""
    add_slack(corpus)
    return corpus
