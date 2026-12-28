"""Command line entry point: `notmuch-browser`."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import webbrowser
from pathlib import Path

import mailpack
from aiohttp import web

from . import __version__
from .app import create_app, default_static_dir
from .notmuch import Notmuch, NotmuchError

HOST = "127.0.0.1"  # the server never binds anything else


def default_slack_labels() -> Path:
    """Where slack2notmuch writes its labels.json: its default attachment store."""
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data) / "slack-archive" / "labels.json"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="notmuch-browser",
        description="Browse and tag the mail of a mailpackfs store in a local web UI.",
    )
    parser.add_argument("--port", type=int, default=8800, help="port on 127.0.0.1 (default 8800)")
    parser.add_argument(
        "--notmuch-config",
        metavar="FILE",
        help="notmuch configuration file the store was indexed with "
        "(default: the usual notmuch lookup)",
    )
    parser.add_argument(
        "--store",
        metavar="DIR",
        help="mailpack store, with its --notmuch-config "
        "(default: the store of the mailpackfs configuration)",
    )
    parser.add_argument(
        "--slack-labels",
        metavar="FILE",
        type=Path,
        default=None,
        help="names for Slack DM tags, written by slack2notmuch "
        "(default: $XDG_DATA_HOME/slack-archive/labels.json)",
    )
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    if args.store and not args.notmuch_config:
        parser.error("--store needs --notmuch-config")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    nm = Notmuch(store=args.store, config=args.notmuch_config)
    try:
        asyncio.run(nm.open())
    except NotmuchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not (default_static_dir() / "index.html").is_file():
        print("warning: the UI bundle is missing, run `npm ci && npm run build`", file=sys.stderr)
    url = f"http://{HOST}:{args.port}/"
    app = create_app(nm, slack_labels=args.slack_labels or default_slack_labels())

    async def announce(_app: web.Application) -> None:
        print(f"mailpack {mailpack.library_version()}, serving on {url} (Ctrl+C to stop)", flush=True)
        if not args.no_browser:
            webbrowser.open(url)

    app.on_startup.append(announce)
    try:
        # Ctrl+C does not wait for long for requests that a stuck daemon holds up.
        web.run_app(app, host=HOST, port=args.port, print=None, shutdown_timeout=1.0)
    except OSError as exc:
        print(f"error: cannot listen on {HOST}:{args.port}: {exc.strerror}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
