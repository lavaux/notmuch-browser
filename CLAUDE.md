# notmuch-browser

Local web UI over the notmuch index of a mailpackfs store, read through the `mailpack` Python library. Python (aiohttp) REST API in `src/notmuch_browser/`, vanilla JS and CSS in `web/src/` bundled by webpack into `src/notmuch_browser/static/` (gitignored, shipped in the wheel).

## Commands

- `uv sync && npm ci` set up. uv builds `mailpack` from its git repository (SSH access and cargo, about a minute the first time).
- `npm run build` compile the UI. `npm run dev` rebuilds on change (the Python server serves `static/`, reload the page).
- `uv run pytest` run the tests. They use throwaway stores with their own daemon (`tests/scratch_store.py`, which needs the `mailpackfs` command) and must never touch `/home/lavaux/Mail` or any real store.
- `uv run python scripts/fixture_db.py /tmp/nb-fixture` makes a fixture store, and with `--run` serves the app on it. `node scripts/shots.mjs /tmp/nb-fixture` runs the browser checks and writes screenshots to `shots/`.
- `npm run icons` renders the PNG icons from the SVGs in `web/icons/`. Run it after editing either SVG and commit the result.
- `scripts/release.sh` builds the wheel and sdist and checks them. It never uploads. Publishing is a separate step that needs the owner's go.

## Build order

`npm ci`, `npm run build`, then `uv build`. A wheel built before webpack has run has no UI. `hatch_build.py` refuses that build.

## Rules

- Never start the `notmuch` command. `notmuch.py` is the only module that opens the store. Tag names and ids are validated there before they reach a query or a tag change.
- Use the store in client mode only, through the running daemon. A store opened directly is locked, and the daemon and its mounts stay down.
- `mailpack` is pinned by a git tag in `pyproject.toml`. Keep it at the daemon's version. A bump also changes the `--with` line of the README.
- The only write path is `Search.tag`. Never call `Search.sync`. Do not add indexing, sending or deleting.
- The server binds 127.0.0.1 only. Keep the Host, Origin and content type checks in `app.py`. `tests/test_app.py` has the cases that must stay red when a check is removed.
- HTML mail is hostile input. Sanitise with nh3 (`render.py`), serve it as its own document with an explicit CSP, show it in `<iframe sandbox="allow-popups allow-popups-to-escape-sandbox">` with no scripts and no same-origin.
- In `web/src` never put untrusted strings through `innerHTML`. Use `h()` from `dom.js` (text nodes and `setAttribute`). `Element.append` turns arrays and `null` into text, so use the `append` helper from `dom.js` for those.
- Under `prefers-reduced-motion` the reset leaves a 0.01ms transition, so a style read right after a change can be stale for a frame. Tests wait for the value.
- Every call has a timeout, set when it opens the store. When the daemon is away, stuck or busy the adapter raises `DatabaseBusy` (HTTP 503). The daemon still finishes a request the app gave up on, so a write that had started may still land, and the message must say so. One that never started says that nothing was changed.
- Tag counts load lazily and are cached for 30 s. Counting 8 tags took 0.06 s on a 112k-thread store (it took 7 s with the notmuch command).
- Playwright is pinned to 1.62.0 to match the cached Chromium. Bumping it needs `npx playwright install chromium`.
- No em dashes in prose, docs or commit messages.

## Design

`PRODUCT.md` holds product truth and `DESIGN.md` a short map of the built visual system, with the full text in `.impeccable/design-full.md`. The direction is the category standard (Gmail-like three panes, neutral greys, one blue accent), chosen by the owner. Use the impeccable skill in `.claude/skills/impeccable` for UI changes and read `reference/craft-floor.md` before editing UI.
