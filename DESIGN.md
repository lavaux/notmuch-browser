---
name: Notmuch Browser
description: A local three-pane mail browser in blue-tinted greys with one blue accent, five category hues for tags and senders, light and dark.
colors:
  primary: "#1b57c7"
  primary-ink: "#ffffff"
  primary-soft: "#e1eafa"
  canvas: "#f3f5f8"
  surface: "#ffffff"
  hover: "#e9edf3"
  hairline: "#dde2ea"
  hairline-strong: "#bcc4d0"
  text: "#1a1d24"
  text-secondary: "#444b59"
  text-tertiary: "#5d6574"
  flag-amber: "#94500a"
  flag-soft: "#fdf0dc"
  unread-wash: "#f0f5ff"
  highlight: "#ffe58a"
  danger: "#b3261e"
  danger-soft: "#fdecea"
  warn: "#6b4300"
  warn-soft: "#fff1cf"
  toast: "#262a33"
  toast-text: "#f1f3f7"
  toast-link: "#a9c7ff"
typography:
  title:
    fontFamily: "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "-0.01em"
  headline:
    fontFamily: "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
    fontSize: "1rem"
    fontWeight: 600
    lineHeight: 1.5
    letterSpacing: "-0.01em"
  body:
    fontFamily: "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
    fontSize: "0.906rem"
    fontWeight: 400
    lineHeight: 1.62
  ui:
    fontFamily: "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
    fontSize: "0.78rem"
    fontWeight: 400
    lineHeight: 1.5
  mono:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"
    fontSize: "0.78rem"
    fontWeight: 400
    lineHeight: 1.5
rounded:
  xs: "4px"
  control: "6px"
  pane: "8px"
  pill: "9px"
  chip: "13px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "24px"
components:
  button:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "32px"
  button-hover:
    backgroundColor: "{colors.hover}"
  button-pressed:
    backgroundColor: "{colors.primary-soft}"
    textColor: "{colors.primary}"
  button-flag-pressed:
    backgroundColor: "{colors.flag-soft}"
    textColor: "{colors.flag-amber}"
  icon-button:
    textColor: "{colors.text-secondary}"
    rounded: "{rounded.control}"
    size: "36px"
  mode-switch:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text-secondary}"
    rounded: "{rounded.control}"
    height: "32px"
  mode-option-pressed:
    backgroundColor: "{colors.primary-soft}"
    textColor: "{colors.primary}"
    rounded: "{rounded.xs}"
  search-field:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.pane}"
    height: "40px"
  rail-item:
    textColor: "{colors.text-secondary}"
    rounded: "{rounded.control}"
    height: "32px"
    padding: "0 12px"
  rail-item-active:
    backgroundColor: "{colors.primary-soft}"
    textColor: "{colors.primary}"
  thread-row:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text-secondary}"
    padding: "8px 16px 8px 12px"
  thread-row-unread:
    backgroundColor: "{colors.unread-wash}"
    textColor: "{colors.text}"
  thread-row-hover:
    backgroundColor: "{colors.hover}"
  thread-row-selected:
    backgroundColor: "{colors.primary-soft}"
  tag-chip:
    textColor: "{colors.text}"
    typography: "{typography.label}"
    rounded: "{rounded.chip}"
    height: "26px"
  toast:
    backgroundColor: "{colors.toast}"
    textColor: "{colors.toast-text}"
    rounded: "{rounded.pane}"
    padding: "6px 6px 6px 16px"
  about-dialog:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.pane}"
    padding: "24px"
    width: "400px"
---

# Design System: Notmuch Browser

<!-- impeccable:design-map -->
Name: Notmuch Browser
Colors: primary: primary #1b57c7; tertiary: flag-amber #94500a; neutral: canvas #f3f5f8; primary: primary-ink #ffffff; primary: primary-soft #e1eafa; primary: toast-link #a9c7ff (+16 more in the sidecar)
Fonts: system-ui (title, headline, body, ui, label); ui-monospace (mono)
Type sizes: title 1.25rem, headline 1rem, body 0.906rem, ui 0.875rem, label 0.78rem, mono 0.78rem
Spacing: xs 4px, sm 8px, md 12px, lg 16px, xl 24px
Radius: xs 4px, control 6px, pane 8px, pill 9px, chip 13px
North Star: "The Standard Webmail, Played Straight"
Rules:
- The One Accent Rule. Blue is the only colour for action, selection and focus.
- The Meaning Colour Rule. Amber and red appear only where they report state: a flag the user set, a busy database, an error.
- The Theme Resolution Rule. boot.js writes the resolved theme to the root data-theme attribute before first paint.
- The Tabular Rule. Tabular numerals are set on the body and inherited everywhere.
- The Weight Is State Rule. Weight 600 means unread, selected or active, or a heading.
- The Flat-By-Default Rule. Panes, rows, chips and buttons carry no shadow.
Don't:
- Don't add a hue beyond the five, use a category hue for an action or a state, or add gradients or purely decorative colour.
- Don't put a shadow on anything that does not float over content.
- Don't use cards as structure; panes and hairlines carry it.
- Don't use amber or red for anything but the flag, the busy state and errors.
- Don't put text lighter than the tertiary ink on any surface.
- Don't load external fonts or hosts, or use emoji or glyph icons in the interface.
- Don't auto-size the HTML mail frame.
Do:
- Do take every colour from the custom properties in tokens.css and give each new role a light and a dark value.
- Do carry state with weight 600, the 8px dot and the pill or ring shapes, then let colour reinforce it.
- Do take a tag's or sender's hue from the hash in hue.js and keep every hued element labelled with its text.
- Do keep controls at 32px (36px icon buttons, 40px search) and 6px radius, panes at 8px.
- Do set dates and counts in tabular numerals at the label size in tertiary ink.
- Do use the 2px accent focus outline everywhere and keep every control keyboard operable.
- Do author icons inline as SVG with a single 1.5px stroke.
- (+1 more)
Components (21): Buttons, Mode switch, Search field, Tag rail, Thread list, Reader and messages, Slack threads, Slack emoji, Slack stream, HTML mail frame, Toast, About dialog, Button, Icon Button, Mode Switch, Search Field, Rail Item, Thread Row, Tag Chip, Stream Message, About Dialog
Map: web/icons/icon.svg
Map: web/icons/favicon.svg
Map: scripts/emoji_table.mjs
Map: web/src/emoji-table.json
Full: .impeccable/design-full.md (read a section when you need its detail)
