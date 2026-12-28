import json
import signal
import socket
import subprocess
import sys
import time
from importlib import metadata

import mailpack
import pytest

from notmuch_browser.app import create_app


@pytest.fixture
def static_dir(tmp_path):
    root = tmp_path / "static"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>stub</title>")
    (root / "assets" / "app.js").write_text("console.log('stub')")
    return root


@pytest.fixture
async def client(aiohttp_client, nm, static_dir):
    return await aiohttp_client(create_app(nm, static_dir))


def origin(client):
    return f"http://127.0.0.1:{client.port}"


async def post(client, path, body, **headers):
    return await client.post(path, json=body, headers={"Origin": origin(client), **headers})


# ------------------------------------------------------------------- security


async def test_foreign_host_is_rejected(client):
    for host in ("evil.example", f"127.0.0.1:{client.port + 1}", "127.0.0.1", "localhost"):
        resp = await client.get("/api/tags", headers={"Host": host})
        assert resp.status == 403, host


async def test_loopback_hosts_are_accepted(client):
    resp = await client.get("/api/tags", headers={"Host": f"localhost:{client.port}"})
    assert resp.status == 200


async def test_cross_site_fetch_is_rejected(client):
    resp = await client.get("/api/tags", headers={"Sec-Fetch-Site": "cross-site"})
    assert resp.status == 403


async def test_cross_site_is_refused_except_inline_image_parts(client):
    cross = {"Sec-Fetch-Site": "cross-site"}
    image = {**cross, "Sec-Fetch-Dest": "image"}
    part = "/api/message/cid%40test/part/5"
    assert (await client.get(part, headers=image)).status == 200
    assert (await client.get(part, headers=cross)).status == 403
    assert (await client.get("/api/tags", headers=image)).status == 403
    assert (await client.get("/api/thread/deadbeef", headers=image)).status == 403
    assert (await client.get("/api/message/cid%40test/html", headers=image)).status == 403


async def test_post_needs_matching_origin(client):
    body = {"add": ["x"], "remove": []}
    assert (await client.post("/api/message/plain1@test/tags", json=body)).status == 403
    resp = await client.post(
        "/api/message/plain1@test/tags", json=body, headers={"Origin": "http://evil.example"}
    )
    assert resp.status == 403


async def test_post_needs_json_content_type(client):
    resp = await client.post(
        "/api/message/plain1@test/tags",
        data='{"add":["x"]}',
        headers={"Origin": origin(client), "Content-Type": "text/plain"},
    )
    assert resp.status == 415


async def test_security_headers(client):
    resp = await client.get("/api/tags")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert "default-src 'none'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["Cache-Control"] == "no-store"
    assert "Access-Control-Allow-Origin" not in resp.headers


# ---------------------------------------------------------------------- reads


async def test_search_paginates(client):
    first = await (await client.get("/api/search", params={"q": "*", "limit": 4})).json()
    assert len(first["threads"]) == 4 and first["has_more"] is True
    rest = await (
        await client.get("/api/search", params={"q": "*", "limit": 50, "offset": 4})
    ).json()
    assert rest["has_more"] is False
    assert {t["thread"] for t in first["threads"]}.isdisjoint({t["thread"] for t in rest["threads"]})
    assert "filename" not in first["threads"][0]


async def test_search_limit_is_capped(client):
    resp = await client.get("/api/search", params={"limit": 5000})
    assert resp.status == 400
    assert (await client.get("/api/search", params={"offset": "x"})).status == 400


async def test_bad_query_gives_400(client):
    resp = await client.get("/api/search", params={"q": "foo AND ("})
    assert resp.status == 400
    assert (await resp.json())["kind"] == "bad_request"


async def test_count_messages_by_default_and_threads_on_request(client, corpus):
    messages = (await (await client.get("/api/count", params={"q": "*"})).json())["count"]
    threads = (
        await (await client.get("/api/count", params={"q": "*", "unit": "threads"})).json()
    )["count"]
    assert messages == int(corpus.cli("count", "--", "*")) == 23
    assert threads == int(corpus.cli("count", "--output=threads", "--", "*"))
    assert threads < messages
    assert (await client.get("/api/count", params={"unit": "bytes"})).status == 400


async def test_tags_and_counts(client):
    tags = (await (await client.get("/api/tags")).json())["tags"]
    assert "inbox" in tags
    counts = (await (await client.get("/api/tags/counts")).json())["counts"]
    assert set(counts) == set(tags)
    assert counts["flagged"] == 0


async def test_thread_endpoint(client, corpus):
    resp = await client.get(f"/api/thread/{corpus.thread_of('long0@test')}")
    data = await resp.json()
    assert data["subject"] == "Long thread"
    assert len(data["messages"]) == 12
    assert "/tmp" not in str(data)


async def test_thread_with_raw_8bit_body(client, raw8bit):
    resp = await client.get(f"/api/thread/{raw8bit}")
    assert resp.status == 200
    assert "Café" in str(await resp.json())
    html = await client.get("/api/message/raw8bit@test/html")
    assert html.status == 200
    assert "Café" in await html.text()


async def test_thread_id_is_validated(client):
    assert (await client.get("/api/thread/not-hex!")).status == 400
    assert (await client.get("/api/thread/deadbeef")).status == 404


async def test_message_id_with_slash_and_plus(client):
    resp = await client.get("/api/message/odd%2Fid%2Bx%40test/part/1")
    assert resp.status == 200
    assert b"slash and a plus" in await resp.read()


# ---------------------------------------------------------------- attachments


async def test_attachment_download_is_forced_and_sandboxed(client):
    resp = await client.get("/api/message/attach@test/part/3")
    assert resp.status == 200
    assert resp.headers["Content-Disposition"].startswith("attachment;")
    assert "report.pdf" in resp.headers["Content-Disposition"]
    assert resp.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert (await resp.read()).startswith(b"%PDF")


async def test_part_ids_are_validated(client):
    for bad in ("..%2F..%2Fetc%2Fpasswd", "x", "0", "-1", "99"):
        resp = await client.get(f"/api/message/attach@test/part/{bad}")
        assert resp.status in (400, 404), bad
    assert (await client.get("/api/message/missing@test/part/1")).status == 404


# ----------------------------------------------------------------- HTML mail


async def test_html_document_is_sanitised_with_explicit_csp(client):
    resp = await client.get("/api/message/hostile@test/html")
    assert resp.status == 200
    csp = resp.headers["Content-Security-Policy"]
    assert f"img-src {origin(client)}" in csp
    assert "'self'" not in csp.split("frame-ancestors")[0]
    text = await resp.text()
    for bad in ("<script", "onerror", "onload", "javascript:", "evil.example"):
        assert bad not in text


async def test_cid_image_is_served_and_html_points_at_it(client):
    text = await (await client.get("/api/message/cid@test/html")).text()
    assert "/api/message/cid%40test/part/5" in text
    img = await client.get("/api/message/cid%40test/part/5")
    assert img.status == 200
    assert img.content_type == "image/png"


async def test_message_without_html_gives_404(client):
    assert (await client.get("/api/message/plain1@test/html")).status == 404


# ----------------------------------------------------------------- tag writes


async def test_flag_round_trip(client, corpus):
    resp = await post(client, "/api/message/plain1@test/tags", {"add": ["flagged"], "remove": []})
    assert resp.status == 200
    assert (await resp.json())["changed"]["add"] == {"flagged": ["plain1@test"]}
    assert "flagged" in corpus.tags_of("plain1@test")
    resp = await post(client, "/api/message/plain1@test/tags", {"add": [], "remove": ["flagged"]})
    assert (await resp.json())["changed"]["remove"] == {"flagged": ["plain1@test"]}
    assert "flagged" not in corpus.tags_of("plain1@test")


async def test_undo_on_partly_flagged_thread_restores_exact_state(client, corpus):
    before = {i: corpus.tags_of(f"mixed{i}@test") for i in range(3)}
    assert "flagged" in before[1] and "flagged" not in before[0]
    tid = corpus.thread_of("mixed0@test")
    resp = await post(client, f"/api/thread/{tid}/tags", {"add": ["flagged"], "remove": []})
    changed = (await resp.json())["changed"]
    assert sorted(changed["add"]["flagged"]) == ["mixed0@test", "mixed2@test"]
    changes = [
        {"id": i, "add": [], "remove": ["flagged"]} for i in changed["add"]["flagged"]
    ]
    resp = await post(client, "/api/messages/tags", {"changes": changes})
    assert (await resp.json())["applied"] == 2
    after = {i: corpus.tags_of(f"mixed{i}@test") for i in range(3)}
    assert after == before


async def test_tag_counts_cache_is_invalidated_by_writes(client):
    counts = (await (await client.get("/api/tags/counts")).json())["counts"]
    assert counts["flagged"] == 0
    await post(client, "/api/message/plain1@test/tags", {"add": ["flagged", "unread"], "remove": []})
    counts = (await (await client.get("/api/tags/counts")).json())["counts"]
    assert counts["flagged"] == 1


async def test_tag_write_validation(client):
    for body in (
        {"add": ["-evil"]},
        {"add": ["a b"]},
        {"add": "flagged"},
        {"add": [1]},
        {"add": ["x"], "remove": ["x"]},
        {},
        {"add": [f"t{i}" for i in range(50)]},
    ):
        resp = await post(client, "/api/message/plain1@test/tags", body)
        assert resp.status == 400, body
    resp = await post(client, "/api/messages/tags", {"changes": []})
    assert resp.status == 400
    resp = await post(client, "/api/messages/tags", {"changes": [{"id": 5}]})
    assert resp.status == 400


async def test_a_daemon_away_gives_503_until_it_is_back(client, corpus):
    assert (await client.get("/api/count")).status == 200
    corpus.stop()
    for resp in (
        await client.get("/api/count"),
        await post(client, "/api/message/plain1@test/tags", {"add": ["flagged"]}),
    ):
        assert resp.status == 503
        assert resp.headers["Retry-After"] == "5"
        body = await resp.json()
        assert body["kind"] == "busy" and "not running" in body["error"]
    corpus.start()
    resp = await post(client, "/api/message/plain1@test/tags", {"add": ["flagged"]})
    assert resp.status == 200


async def test_counts_are_forgotten_after_a_failed_write(client, nm, corpus):
    counts = (await (await client.get("/api/tags/counts")).json())["counts"]
    assert counts["flagged"] == 0
    nm.write_timeout = 0.5
    changes = [{"id": "plain1@test", "add": ["flagged"], "remove": []}]
    with corpus.locked():
        resp = await post(client, "/api/messages/tags", {"changes": changes})
        assert resp.status == 503
        assert "may still be applied" in (await resp.json())["error"]
    corpus.wait_for_tag("plain1@test", "flagged")
    counts = (await (await client.get("/api/tags/counts")).json())["counts"]
    assert counts["flagged"] == 1


async def test_an_id_that_is_not_text_gives_400(client):
    changes = [{"id": "\ud800@test", "add": ["x"], "remove": []}]
    resp = await post(client, "/api/messages/tags", {"changes": changes})
    assert resp.status == 400


# ---------------------------------------------------------------------- about


async def test_about_gives_the_installed_versions(client):
    resp = await client.get("/api/about")
    assert resp.status == 200
    assert await resp.json() == {
        "version": metadata.version("notmuch-browser"),
        "mailpack": mailpack.library_version(),
    }


# --------------------------------------------------------------------- static


async def test_static_files_are_served(client):
    resp = await client.get("/")
    assert resp.status == 200
    assert "stub" in await resp.text()
    assert resp.headers["Cache-Control"] == "no-cache"
    assert (await client.get("/assets/app.js")).status == 200


async def test_static_path_traversal_is_refused(client):
    resp = await client.get("/assets/..%2F..%2Findex.html")
    assert resp.status in (403, 404)
    resp = await client.get("/assets/%2e%2e/index.html")
    assert resp.status in (403, 404)


async def test_missing_bundle_gives_a_clear_503(aiohttp_client, nm, tmp_path):
    client = await aiohttp_client(create_app(nm, tmp_path / "nothing"))
    resp = await client.get("/")
    assert resp.status == 503
    assert "npm" in await resp.text()


# --------------------------------------------------------------- slack labels


async def labels_client(aiohttp_client, nm, static_dir, path):
    return await aiohttp_client(create_app(nm, static_dir, slack_labels=path))


async def test_slack_labels_are_served_and_filtered(aiohttp_client, nm, static_dir, tmp_path):
    path = tmp_path / "labels.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "labels": {
                    "slack/acme/d0dm": "  Zoé Ünïcode ",
                    "slack/acme/d0long": "x" * 500,
                    "slack/acme/empty": "   ",
                    "not-a-slack-tag": "Nope",
                    "slack/acme/UPPER": "Nope",
                    "slack/acme/d0num": 7,
                },
            }
        ),
        encoding="utf-8",
    )
    client = await labels_client(aiohttp_client, nm, static_dir, path)
    resp = await client.get("/api/slack/labels")
    assert resp.status == 200
    labels = (await resp.json())["labels"]
    assert labels == {"slack/acme/d0dm": "Zoé Ünïcode", "slack/acme/d0long": "x" * 200}


async def test_slack_labels_change_without_a_restart(aiohttp_client, nm, static_dir, tmp_path):
    path = tmp_path / "labels.json"
    client = await labels_client(aiohttp_client, nm, static_dir, path)
    assert (await (await client.get("/api/slack/labels")).json()) == {"labels": {}}
    path.write_text('{"version": 1, "labels": {"slack/acme/d0dm": "Jane"}}', encoding="utf-8")
    assert (await (await client.get("/api/slack/labels")).json())["labels"] == {"slack/acme/d0dm": "Jane"}


@pytest.mark.parametrize(
    "content",
    ["not json", '{"version": 2, "labels": {"slack/a/b": "x"}}', '{"version": 1, "labels": []}', "[]"],
)
async def test_bad_slack_labels_file_gives_no_labels(aiohttp_client, nm, static_dir, tmp_path, content):
    path = tmp_path / "labels.json"
    path.write_text(content, encoding="utf-8")
    client = await labels_client(aiohttp_client, nm, static_dir, path)
    assert (await (await client.get("/api/slack/labels")).json()) == {"labels": {}}


async def test_slack_labels_keep_the_host_check(aiohttp_client, nm, static_dir, tmp_path):
    client = await labels_client(aiohttp_client, nm, static_dir, tmp_path / "labels.json")
    resp = await client.get("/api/slack/labels", headers={"Host": "evil.example"})
    assert resp.status == 403


def test_ctrl_c_does_not_wait_for_a_stuck_daemon(corpus):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    args = ["--no-browser", "--port", str(port), "--store", str(corpus.store)]
    args += ["--notmuch-config", str(corpus.config)]
    with subprocess.Popen(
        [sys.executable, "-m", "notmuch_browser", *args],
        env=corpus.env(),
        stdout=subprocess.PIPE,
        text=True,
    ) as server:
        try:
            assert "serving on" in server.stdout.readline()
            corpus.pause()
            with socket.create_connection(("127.0.0.1", port), timeout=5) as request:
                head = f"GET /api/count HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n"
                request.sendall(head.encode())
                time.sleep(0.5)
                server.send_signal(signal.SIGINT)
                server.wait(10)
        finally:
            server.kill()
