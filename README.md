# notmuch-browser

A small web UI to search, read and tag the mail of a mailpackfs store, with the query language of [notmuch](https://notmuchmail.org). It runs on your own machine and reads the store through the `mailpack` library. Your mail never leaves the computer it is on.

![Three panes: tags, threads, reader](docs/screenshot.png)

## Install

You need Linux, Python 3.11 or newer, and a [mailpackfs](https://git.guilhem-lavaux.eu/guilhem/mailpackfs) store whose daemon is running (`systemctl --user start mailpackfs`). A plain notmuch database is no longer supported, and the `notmuch` command is not used.

The `mailpack` library is not on PyPI, so this version is not either. Installing it needs SSH access to the mailpackfs repository and a Rust toolchain. Build the wheel with `scripts/release.sh` (see [Releasing](#releasing)), then:

```sh
uv tool install dist/notmuch_browser-*.whl --with "mailpack @ git+ssh://git@git.guilhem-lavaux.eu:2200/guilhem/mailpackfs.git@v0.2.0-pre.10#subdirectory=mailpack-capi/python"
notmuch-browser
```

Keep the `--with` part: without it, `uv` looks for a `mailpack` on PyPI, which is not this one. The library and the daemon should have the same version.

The server listens on `http://127.0.0.1:8800/` and opens your browser. Options:

| Option | Meaning |
|---|---|
| `--port N` | listen on another port (default 8800) |
| `--notmuch-config FILE` | the notmuch configuration file the store was indexed with (default: the one notmuch would read) |
| `--store DIR` | another mailpack store, together with its `--notmuch-config` (default: the store of the mailpackfs configuration) |
| `--slack-labels FILE` | names for Slack DM tags, written by `slack2notmuch` (default `$XDG_DATA_HOME/slack-archive/labels.json`, else `~/.local/share/slack-archive/labels.json`) |
| `--no-browser` | do not open a browser window |

## Using it

Type a notmuch query in the search field and press Enter. The help button next to the field lists the common prefixes, and `man notmuch-search-terms` has the full syntax. The index refuses a few of its forms with an error: regular expressions (`from:/ali.*/`), wildcards (`allocat*`), date words (`date:yesterday`) and `-word` (use `not word`). A thread with a chain of more than about 120 replies cannot be shown. The left rail holds saved searches (Inbox, Unread, Flagged, All mail) and every tag, with the number of unread threads loading in the background.

| Key | Action |
|---|---|
| `/` | focus the search field |
| `j` / `k` | next and previous thread |
| `f` | flag or unflag the open thread |
| `u` | mark the open thread read, or unread |
| `t` | add a tag to the open thread |
| `z` | undo the last change |

Opening a thread does not mark it read. "Mark read" next to Flag (or `u`) removes `unread` from the whole thread; "Mark unread" marks only its last message, so the replies do not all turn new.

Tag changes show an Undo button. Undo restores exactly the messages that the change touched, so a thread that was only partly flagged returns to its earlier state. The last 20 changes are kept: `z` undoes them one after the other, newest first.

HTML mail is cleaned and shown in a sandboxed frame. Scripts, forms, styles and remote images are removed, so tracking pixels do not load. Inline images that belong to the message are shown. Attachments download as files.

### Slack

The Mail | Slack switch in the top bar separates Slack messages from mail. Slack exports become notmuch messages through `slack2notmuch`, a command-line tool that ships with the Slack Channel Exporter extension (`tools/slack2notmuch/` in its repository). It tags every Slack message `slack`, `slack/<workspace>`, `slack/<workspace>/<channel>` and, for direct messages, `slack/dm`, and never `inbox`. In Mail mode every search leaves out `tag:slack`. In Slack mode every search keeps only `tag:slack`, and the rail lists each workspace with its channels and their unread threads. A direct message is tagged with its id; when `slack2notmuch` recorded the other person's name in its labels file, the rail and the thread pills show that name instead, with the chat icon. A group DM shows its people the same way (`Bob Roe; Jane Doe`), and hovering a name the rail cuts short shows it whole. The file is only read, at each reload of the tags; a missing or unreadable one just leaves the ids. Images in Slack messages are shown inline, and emoji shortcodes such as `:warning:` or `:+1::skin-tone-3:` show as emoji, in the text and the subjects (search still matches the shortcode). A workspace's own emoji, which the export carries no image for, shows its `:name:` in a small box. notmuch-browser itself does not import anything.

Slack mode opens as a message stream, the way Slack shows a channel: the oldest message at the top, the newest at the bottom where the view opens, and "Show older messages" to go further back. A message with replies shows how many and who answered; click it to unfold the replies under it, and again to fold them. Each message offers "Mark read" or "Mark unread" and "Flag" or "Unflag" (on hover with a mouse, always on a touch screen); flagged messages show a flag, and the rail has a Flagged search. "Open thread" opens the thread in the reader, where tags work as for mail. The List | Stream switch at the top of the pane goes back to the thread list. The list view adds `v=list` to the URL, so it survives a reload and can be linked. Reading the stream changes no tag; only those buttons do.

The light and dark themes follow your system. The button in the top bar overrides it and the choice is remembered in the browser. The info button at the right end shows the versions of notmuch-browser and of the `mailpack` library it runs with (on a phone, it is at the foot of the tag drawer).

## What it does to your mail

Reading changes nothing. The only write is a tag change. It never indexes, sends, composes or deletes.

Read this if you use `maildir.synchronize_flags=true` (the notmuch default): changing the `unread`, `flagged`, `replied`, `draft` or `passed` tags renames the message files in your Maildir, because mailpackfs, like notmuch, keeps the Maildir flags in step. If an IMAP sync tool also works on that Maildir, avoid tagging while it runs. If the mailpackfs daemon stops or does not answer, requests fail with a clear message and work again once it is back. A tag change that was already sent may still be applied then, and the message says so.

## Security model

- The server binds `127.0.0.1` only. There is no option to change that and there is no login.
- Requests with an unexpected `Host` header are refused, which stops DNS rebinding. Writes also need a matching `Origin` and a JSON content type, and cross-site requests are refused.
- The one cross-site request that is served is the image load of a message's inline `cid:` image from the sandboxed mail frame, because a browser labels that frame's requests cross-site. A foreign web page could use it only to learn that an image part exists and how large it is, and only if it already knew the message id.
- Attachments are always sent as downloads with a restrictive content security policy.
- On a shared machine other local users can reach the port. Do not run it there.

## Development

```sh
uv sync
npm ci
npm run build          # compiles web/src into src/notmuch_browser/static
uv run pytest          # tests use throwaway stores, never your real one
uv run python scripts/fixture_db.py /tmp/nb-fixture --run    # the app on a made-up store
```

`npm run dev` rebuilds on change. The Python server serves the built files, so reload the page.

The first `uv sync` compiles `mailpack`, which takes about a minute. The tests also need the `mailpackfs` command, to make their stores.

`node scripts/shots.mjs /tmp/nb-fixture` drives the real UI with Playwright against that store, checks behaviour and writes screenshots.

### Releasing

```sh
scripts/release.sh
```

builds the bundle, then the wheel and sdist, and checks their contents. The bundle is not stored in git, so a wheel built without `npm run build` would have no UI. The build refuses to run in that case. The script does not upload anything. Do not publish the wheel before `mailpack` is on PyPI.

## License

MIT
