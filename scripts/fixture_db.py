"""Create a throwaway mailpack store from the test corpus, and run notmuch-browser on it.

    uv run python scripts/fixture_db.py /tmp/nb-fixture
    uv run python scripts/fixture_db.py /tmp/nb-fixture --run [notmuch-browser options]

A store already in the directory is kept as it is. With `--run`, a scratch mailpackfs daemon
serves the store while notmuch-browser runs, and both end together.
"""

import signal
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))

from conftest import add_slack, message_files  # noqa: E402
from scratch_store import ScratchStore  # noqa: E402


def fill(store: ScratchStore) -> None:
    store.create()
    store.put(message_files())
    # A few user tags so screenshots show the category colours.
    for tags, mid in (
        (["flagged"], "mixed1@test"),
        (["project-x", "travel"], "plain1@test"),
        (["lists/hpc"], "attach@test"),
        (["receipts", "project-x", "travel"], "long0@test"),
        (["notes"], "mixed0@test"),
        (["lists/hpc", "archive"], "cid@test"),
    ):
        store.notmuch("tag", *[f"+{t}" for t in tags], "--", f'id:"{mid}"')
    # Slack messages in their own folder, tagged as slack2notmuch tags them.
    add_slack(store)


def run(store: ScratchStore, options: list[str]) -> int:
    # Before anything starts, so a signal always reaches the cleanup below.
    def stop(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    app = None
    try:
        store.start()
        command = [
            sys.executable, "-m", "notmuch_browser",
            "--store", str(store.store), "--notmuch-config", str(store.config), *options,
        ]  # fmt: skip
        app = subprocess.Popen(command, env=store.env())
        return app.wait()
    except KeyboardInterrupt:
        return 130
    finally:
        if app is not None and app.poll() is None:
            app.terminate()
            app.wait()


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0].startswith("-") or args[1:2] not in ([], ["--run"]):
        print(__doc__, file=sys.stderr)
        return 2
    store = ScratchStore(Path(args[0]).resolve())
    try:
        if not store.exists:
            fill(store)
        if args[1:]:
            return run(store, args[2:])
        print(store.store)
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
