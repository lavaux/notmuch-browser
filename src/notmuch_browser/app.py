"""The aiohttp application: a small REST API over the mail index plus the bundled UI."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from urllib.parse import quote

import mailpack
from aiohttp import web

from . import __version__, render, stream
from .notmuch import (
    BadQuery,
    DatabaseBusy,
    NotFound,
    Notmuch,
    NotmuchError,
    message_query,
    thread_query,
)

PAGE_SIZE = 50
COUNTS_TTL = 30.0
MAX_BATCH = 1000
MAX_TAGS_PER_REQUEST = 20
MAX_STREAM_EXCLUDE = 500
NM = web.AppKey("nm", Notmuch)
STATIC = web.AppKey("static", Path)
COUNTS = web.AppKey("counts", dict)
SLACK_LABELS = web.AppKey("slack_labels", object)  # Path | None

# Display names slack2notmuch records for channel tags (1:1 DMs), so the Slack rail can
# show a person instead of a DM id. Tags stay ids; this is a read-only side file.
LABEL_TAG = re.compile(r"^slack/[a-z0-9._-]+/[a-z0-9._-]+$")
MAX_LABEL = 200

APP_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'self'"
)
ATTACHMENT_CSP = "default-src 'none'; sandbox"
# Types a browser could execute if it ever rendered them. They are downloaded as opaque bytes.
RISKY_TYPES = ("text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml")


def default_static_dir() -> Path:
    return Path(str(resources.files("notmuch_browser") / "static"))


# ------------------------------------------------------------------ middleware


def listening_port(request: web.Request) -> int | None:
    transport = request.transport
    sockname = transport.get_extra_info("sockname") if transport else None
    return sockname[1] if sockname else None


def forbidden(reason: str) -> web.Response:
    return web.json_response({"error": reason, "kind": "forbidden"}, status=403)


def is_inline_image(request: web.Request) -> bool:
    """The one cross-site request the app serves itself.

    HTML mail is shown in a sandboxed frame without allow-same-origin, so the browser
    treats that frame as a foreign origin and labels its inline `cid:` image requests
    cross-site. They are plain image loads of a message part, which a foreign page could
    only use to learn that a part exists and how large the image is, and only if it
    already knew the message id. Everything else cross-site stays refused.
    """
    return (
        request.method == "GET"
        and request.headers.get("Sec-Fetch-Dest") == "image"
        and request.path.startswith("/api/message/")
        and "/part/" in request.path
    )


@web.middleware
async def security(request: web.Request, handler):
    port = listening_port(request)
    host = request.headers.get("Host", "")
    if port is None or host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
        return forbidden("unexpected Host header")
    if request.headers.get("Sec-Fetch-Site") == "cross-site" and not is_inline_image(request):
        return forbidden("cross-site request")
    if request.method not in ("GET", "HEAD"):
        if request.headers.get("Origin") != f"http://{host}":
            return forbidden("unexpected Origin header")
        if request.content_type != "application/json":
            return web.json_response(
                {"error": "content type must be application/json", "kind": "bad_request"},
                status=415,
            )
    try:
        response = await handler(request)
    except web.HTTPException:
        raise
    except BadQuery as exc:
        return web.json_response({"error": str(exc), "kind": "bad_request"}, status=400)
    except NotFound as exc:
        return web.json_response({"error": str(exc), "kind": "not_found"}, status=404)
    except DatabaseBusy as exc:
        return web.json_response(
            {"error": str(exc), "kind": "busy"}, status=503, headers={"Retry-After": "5"}
        )
    except NotmuchError as exc:
        return web.json_response({"error": str(exc), "kind": "error"}, status=500)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Content-Security-Policy", APP_CSP)
    if request.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# --------------------------------------------------------------------- helpers


def int_param(request: web.Request, name: str, default: int, low: int, high: int) -> int:
    raw = request.query.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise BadQuery(f"{name} must be an integer") from None
    if not low <= value <= high:
        raise BadQuery(f"{name} must be between {low} and {high}")
    return value


async def read_json(request: web.Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        raise BadQuery("request body is not valid JSON") from None
    if not isinstance(body, dict):
        raise BadQuery("request body must be a JSON object")
    return body


def tag_list(body: dict, key: str) -> list[str]:
    value = body.get(key, [])
    if not isinstance(value, list) or len(value) > MAX_TAGS_PER_REQUEST:
        raise BadQuery(f"{key} must be a short list of tag names")
    if not all(isinstance(t, str) for t in value):
        raise BadQuery(f"{key} must contain strings")
    return value


@contextmanager
def counts_changing(app: web.Application) -> Iterator[None]:
    """Forget the cached tag counts after a write, a failed one too: it may land later."""
    try:
        yield
    finally:
        app[COUNTS].clear()


# ------------------------------------------------------------------- handlers


async def api_search(request: web.Request) -> web.Response:
    nm = request.app[NM]
    query = request.query.get("q", "").strip() or "*"
    offset = int_param(request, "offset", 0, 0, 10_000_000)
    limit = int_param(request, "limit", PAGE_SIZE, 1, PAGE_SIZE)
    rows = await nm.search(query, offset, limit + 1)
    keep = ("thread", "timestamp", "date_relative", "matched", "total", "authors", "subject", "tags")
    threads = [{k: row.get(k) for k in keep} for row in rows[:limit]]
    return web.json_response(
        {"threads": threads, "offset": offset, "limit": limit, "has_more": len(rows) > limit}
    )


async def api_stream(request: web.Request) -> web.Response:
    """Threads as a chat stream: the newest page first, each page in ascending root time.

    Without `before` the page is the newest one. Each answer carries the cursor of the page
    before it in `older` ({before, exclude}), which the client sends back as is.
    """
    nm = request.app[NM]
    query = request.query.get("q", "").strip() or "*"
    limit = int_param(request, "limit", PAGE_SIZE, 1, PAGE_SIZE)
    before = int_param(request, "before", -1, 0, 2**40)
    exclude = [t for t in request.query.get("exclude", "").split(",") if t]
    if len(exclude) > MAX_STREAM_EXCLUDE:
        raise BadQuery(f"exclude takes at most {MAX_STREAM_EXCLUDE} thread ids")
    total, data = await asyncio.gather(
        nm.count(query, "threads"),
        stream.page(nm, query, None if before < 0 else before, exclude, limit),
    )
    return web.json_response({**data, "limit": limit, "total": total})


async def api_count(request: web.Request) -> web.Response:
    query = request.query.get("q", "").strip() or "*"
    unit = request.query.get("unit", "messages")
    count = await request.app[NM].count(query, unit)
    return web.json_response({"count": count, "unit": unit})


async def api_tags(request: web.Request) -> web.Response:
    return web.json_response({"tags": await request.app[NM].tags()})


def read_slack_labels(path: Path | None) -> dict[str, str]:
    """`{tag: name}` from slack2notmuch's labels.json. A missing, unreadable or
    unexpected file gives no labels: the rail then shows the tag's own channel part."""
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != 1:
        return {}
    labels = data.get("labels")
    if not isinstance(labels, dict):
        return {}
    return {
        tag: name.strip()[:MAX_LABEL]
        for tag, name in labels.items()
        if isinstance(tag, str) and LABEL_TAG.match(tag) and isinstance(name, str) and name.strip()
    }


async def api_slack_labels(request: web.Request) -> web.Response:
    # Read per request, so a fresh slack2notmuch run shows without a restart
    labels = await asyncio.to_thread(read_slack_labels, request.app[SLACK_LABELS])
    return web.json_response({"labels": labels})


async def api_tag_counts(request: web.Request) -> web.Response:
    cache = request.app[COUNTS]
    async with cache.setdefault("lock", asyncio.Lock()):
        fresh = cache.get("at") is not None and time.monotonic() - cache["at"] < COUNTS_TTL
        if not fresh:
            nm = request.app[NM]
            counts = await nm.unread_counts(await nm.tags())
            cache["counts"], cache["at"] = counts, time.monotonic()
    return web.json_response({"counts": cache["counts"], "unit": "unread threads"})


async def api_thread(request: web.Request) -> web.Response:
    thread_id = request.match_info["id"]
    nested = await request.app[NM].show_thread(thread_id)
    return web.json_response(render.thread_view(thread_id, nested))


async def change_tags(request: web.Request, scope_of: Callable[[str], str]) -> web.Response:
    """Change the tags of what `scope_of` selects from the id in the path."""
    body = await read_json(request)
    add, remove = tag_list(body, "add"), tag_list(body, "remove")
    with counts_changing(request.app):
        changed = await request.app[NM].apply_tag_changes(
            scope_of(request.match_info["id"]), add, remove
        )
    return web.json_response({"changed": changed})


async def api_thread_tags(request: web.Request) -> web.Response:
    return await change_tags(request, thread_query)


async def api_message_tags(request: web.Request) -> web.Response:
    return await change_tags(request, message_query)


async def api_messages_tags(request: web.Request) -> web.Response:
    body = await read_json(request)
    changes = body.get("changes")
    if not isinstance(changes, list) or not changes or len(changes) > MAX_BATCH:
        raise BadQuery(f"changes must be a list of 1 to {MAX_BATCH} entries")
    entries = []
    for change in changes:
        if not isinstance(change, dict) or not isinstance(change.get("id"), str):
            raise BadQuery("each change needs a message id")
        entries.append(
            {"id": change["id"], "add": tag_list(change, "add"), "remove": tag_list(change, "remove")}
        )
    with counts_changing(request.app):
        await request.app[NM].tag_batch(entries)
    return web.json_response({"applied": len(entries)})


def find_part(message: dict, part: int) -> dict:
    for candidate in render.iter_parts(message.get("body", [])):
        if candidate.get("id") == part:
            return candidate
    raise NotFound("no such part")


def attachment_filename(part: dict, number: int) -> str:
    name = part.get("filename") or f"part-{number}"
    return name.replace("\\", "_").replace("/", "_").replace("\r", " ").replace("\n", " ")


async def api_part(request: web.Request) -> web.Response:
    nm = request.app[NM]
    message_id = request.match_info["id"]
    try:
        number = int(request.match_info["part"])
    except ValueError:
        raise BadQuery("invalid part number") from None
    message = await nm.show_message(message_id)
    part = find_part(message, number)
    data = await nm.get_part(message_id, number)
    ctype = part.get("content-type", "application/octet-stream").split(";")[0].strip().lower()
    if ctype.startswith(RISKY_TYPES) or "/" not in ctype:
        ctype = "application/octet-stream"
    name = attachment_filename(part, number)
    return web.Response(
        body=data,
        content_type=ctype,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
            "Content-Security-Policy": ATTACHMENT_CSP,
        },
    )


async def api_html(request: web.Request) -> web.Response:
    message = await request.app[NM].show_message(request.match_info["id"])
    document = render.html_document_for(message)
    if document is None:
        raise NotFound("message has no HTML part")
    origin = f"http://{request.headers['Host']}"
    csp = (
        f"default-src 'none'; img-src {origin}; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    )
    return web.Response(
        text=document, content_type="text/html", headers={"Content-Security-Policy": csp}
    )


async def api_about(_request: web.Request) -> web.Response:
    return web.json_response({"version": __version__, "mailpack": mailpack.library_version()})


async def index(request: web.Request) -> web.StreamResponse:
    page = request.app[STATIC] / "index.html"
    if not page.is_file():
        return web.Response(
            status=503,
            text="The UI bundle is missing. Run `npm ci && npm run build` and restart.",
        )
    return web.FileResponse(page, headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------------ app


def create_app(
    nm: Notmuch, static_dir: Path | None = None, slack_labels: Path | None = None
) -> web.Application:
    app = web.Application(middlewares=[security])
    app[NM] = nm
    app[STATIC] = static_dir or default_static_dir()
    app[COUNTS] = {}
    app[SLACK_LABELS] = slack_labels
    app.router.add_get("/api/search", api_search)
    app.router.add_get("/api/stream", api_stream)
    app.router.add_get("/api/count", api_count)
    app.router.add_get("/api/tags", api_tags)
    app.router.add_get("/api/tags/counts", api_tag_counts)
    app.router.add_get("/api/slack/labels", api_slack_labels)
    app.router.add_get("/api/thread/{id}", api_thread)
    app.router.add_post("/api/thread/{id}/tags", api_thread_tags)
    app.router.add_post("/api/message/{id}/tags", api_message_tags)
    app.router.add_post("/api/messages/tags", api_messages_tags)
    app.router.add_get(r"/api/message/{id}/part/{part}", api_part)
    app.router.add_get("/api/message/{id}/html", api_html)
    app.router.add_get("/api/about", api_about)
    app.router.add_get("/", index)
    assets = app[STATIC] / "assets"
    if assets.is_dir():
        app.router.add_static("/assets", assets, follow_symlinks=False)
    return app

