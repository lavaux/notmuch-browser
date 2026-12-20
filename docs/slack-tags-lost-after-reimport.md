# Slack messages missing after a database rebuild

Seen on 2026-12-20, after reimporting the mail store with `mailpackfs unpack` and running `notmuch new`.

## Symptom

The Slack tab of notmuch-browser is empty, although `~/Mail/Slack` holds the files and `notmuch new` has run.

## Cause

The reimport rebuilt the notmuch database from scratch (`~/Mail/.notmuch` was recreated). `notmuch new` indexed the Slack files, but gave them only the default `new.tags` (`unread;inbox`).

notmuch-browser finds Slack messages by the tags slack2notmuch writes:

- `slack`
- `slack/<workspace>`
- `slack/<workspace>/<channel>`
- `slack/dm` for direct messages and group DMs

Those tags live only in the notmuch database, not in the files, so a rebuild loses them. slack2notmuch does retag files that lack `tag:slack`, but only for the channels in the exports it is given on that run.

## How to confirm

```sh
notmuch count 'path:Slack/**'                      # files are indexed
notmuch count tag:slack                            # 0 when the tags are lost
notmuch search --output=tags '*' | grep '^slack'   # empty when the tags are lost
```

## Fix

Run `slack2notmuch --retag` (add `--dry-run` first to see the tag batch). It rebuilds the four kinds of tags for every channel folder from the folder names and the `X-Slack-Channel` header, needs no export, and also completes a message that kept `tag:slack` but lost another of its tags.

The shell loop below does the same by hand, for a slack2notmuch without `--retag`. The layout is `Slack/<workspace>/<channel>/`, and folder names are already tag-safe (`[a-z0-9._-]`).

A channel is a DM when its `X-Slack-Channel` header starts with `D` or its folder name starts with `mpdm-`. This is the same rule as `is_dm` in slack2notmuch.

```sh
cd "$(notmuch config get database.mail_root)"
B=$(mktemp)
for d in Slack/*/*/; do
  ws=$(basename "$(dirname "$d")"); ch=$(basename "$d")
  case "$ws$ch" in *[!a-z0-9._-]*) echo "skip unsafe $d" >&2; continue;; esac
  f=$(find "$d" -type f -print -quit)
  id=$(grep -m1 -i '^X-Slack-Channel:' "$f" | awk '{print $2}')
  dm=""
  case "$id" in D*) dm="+slack/dm ";; esac
  case "$ch" in mpdm-*) dm="+slack/dm ";; esac
  echo "+slack +slack/$ws +slack/$ws/$ch ${dm}-inbox -- path:\"Slack/$ws/$ch/**\" and not tag:slack" >> "$B"
done
notmuch tag --batch --input="$B"
```

Every line is scoped to one channel folder, so ordinary mail is never selected. The `and not tag:slack` clause makes it safe to run again.

Then check:

```sh
notmuch count tag:slack                           # equals the count of path:Slack/**
notmuch count 'tag:slack and tag:inbox'           # 0
notmuch count 'path:Slack/** and not tag:slack'   # 0
```

Reload the browser page afterwards. Tag counts are cached for 30 s.

## Result on 2026-12-20

- 44,257 of 44,257 Slack messages tagged, none left in the inbox.
- 192 channel tags over three workspaces, 137 of them DMs (6,001 messages).

## What a rebuild loses for good

- Read state of Slack messages. Their files sit in `new/` with no maildir flags, so they all come back `unread` (40,912 here).
- Any tag set by hand on ordinary mail. Only the maildir flags (read, flagged, replied) survive.
- DM display names are not affected: they live in `$XDG_DATA_HOME/slack-archive/labels.json`, outside the database. 25 of the 137 DMs had no name there, which may predate the rebuild.

## Prevention

`mailpackfs pack` now puts a `notmuch dump` in every bundle unless `--no-notmuch` is given, and `mailpackfs unpack` (or `mailpackfs setup` after `unpack --no-setup`) runs `notmuch new`, restores the dump and checks the result. That keeps the Slack tags, the read state and hand-set tags. Messages that the dump does not cover are listed in `<store>/notmuch-uncovered.txt`; for Slack, `slack2notmuch --retag` tags them.

Without mailpackfs, save the tags with `notmuch dump --output=tags.dump` before a reimport, and bring them back with `notmuch restore --input=tags.dump` after `notmuch new`. Do not add `--accumulate` on a rebuilt database: it would leave `inbox` and `unread` on every message.
