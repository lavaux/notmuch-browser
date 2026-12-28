"""A throwaway mailpack store with its own daemon, for the tests and `scripts/fixture_db.py`.

Everything lives under one directory: the environment of `ScratchStore.env` leads both the
`mailpackfs` command and the library there, never to the store of this user.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import mailpack

ROOT = "Mail"


def isolated(root: Path, runtime: Path) -> dict[str, str]:
    """The variables that locate a store, a daemon and a notmuch configuration."""
    return {
        "HOME": str(root),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_RUNTIME_DIR": str(runtime),
        "NOTMUCH_CONFIG": str(root / "notmuch-config"),
    }


# Read before the variables above.
CLEARED = ("MAILPACKFS_CONFIG", "MAILPACK_NOTMUCH_READONLY")


class ScratchStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.mail = root / "mail"
        self.config = root / "notmuch-config"
        self.store = root / "data" / "mailpack"
        # Not under `root`: a socket path has 108 bytes at most, and pytest's are long.
        self.runtime = Path(tempfile.mkdtemp(prefix="nb-"))
        self.variables = isolated(root, self.runtime)
        self.daemon: subprocess.Popen | None = None

    @property
    def exists(self) -> bool:
        return (self.store / "index.sqlite").is_file()

    def env(self) -> dict[str, str]:
        kept = {k: v for k, v in os.environ.items() if k not in CLEARED}
        return {**kept, **self.variables}

    def mailpackfs(self, *args: str) -> str:
        return subprocess.run(
            ["mailpackfs", *args], env=self.env(), check=True, capture_output=True, text=True
        ).stdout

    def cli(self, *args: str) -> str:
        """mailpackfs answering a notmuch command line, a path apart from the app's own."""
        return self.mailpackfs("notmuch", *args)

    def create(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.config.write_text(
            f"[database]\npath={self.mail}\n\n[user]\nname=Test\nprimary_email=me@example.org\n\n"
            "[new]\ntags=unread;inbox\n\n[maildir]\nsynchronize_flags=true\n"
        )
        self.mailpackfs("init")
        self.mailpackfs("mkroot", ROOT, "--mount", str(self.mail))

    def opened(self) -> mailpack.Store:
        """The store: directly while no daemon runs, which locks it, else through the daemon
        (then XDG_RUNTIME_DIR of this process must be the one in `variables`)."""
        return mailpack.Store.open(self.store)

    def put(self, files: dict[str, bytes]) -> None:
        """Add files, by path under the mail root, and index them."""
        with self.opened() as store:
            for folder in {str(Path(path).parent.parent) for path in files}:
                for sub in ("cur", "new", "tmp"):
                    store.mkdir_p(ROOT, str(Path(folder) / sub))
            for path, data in files.items():
                store.put(ROOT, path, data)
        self.cli("new")

    # ---------------------------------------------------------------- the daemon

    def start(self) -> None:
        for stale in self.runtime.glob("*.sock"):
            stale.unlink()
        # setpriv: the daemon ends with this process, however that ends.
        self.daemon = subprocess.Popen(
            ["setpriv", "--pdeathsig", "KILL", "mailpackfs", "serve", "--no-mount"],
            env=self.env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 10
        while not any(self.runtime.glob("*.sock")):
            if self.daemon.poll() is not None or time.monotonic() > deadline:
                self.stop()
                raise RuntimeError("the scratch mailpackfs daemon did not start")
            time.sleep(0.005)

    def pause(self) -> None:
        self.daemon.send_signal(signal.SIGSTOP)

    def resume(self) -> None:
        self.daemon.send_signal(signal.SIGCONT)

    def kill(self) -> None:
        self.daemon.kill()
        self.daemon.wait()

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Hold the write lock of the index: the daemon still answers reads, and writes wait.
        From another process, as SQLite's locks end when any file of the index is closed in
        the process that has them, and opening the store does that."""
        code = (
            "import sqlite3, sys\n"
            "db = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
            "db.execute('BEGIN IMMEDIATE')\n"
            "print('locked', flush=True)\n"
            "sys.stdin.read()\n"
        )
        with subprocess.Popen(
            [sys.executable, "-c", code, str(self.store / "index.sqlite")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as holder:
            # Leaving closes its input, which ends it.
            assert holder.stdout.readline() == "locked\n"
            yield

    def stop(self) -> None:
        """End the daemon, a paused one too: that one acts on SIGTERM only once resumed."""
        daemon, self.daemon = self.daemon, None
        if daemon is None or daemon.poll() is not None:
            return
        daemon.send_signal(signal.SIGCONT)
        daemon.terminate()
        try:
            daemon.wait(timeout=5)
        except subprocess.TimeoutExpired:
            daemon.kill()
            daemon.wait()

    def close(self) -> None:
        self.stop()
        shutil.rmtree(self.runtime, ignore_errors=True)
