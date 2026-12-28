## [0.2.0-pre.6](https://github.com/lavaux/notmuch-browser/compare/v0.2.0-pre.5...v0.2.0-pre.6) (2026-12-28)

### Bug Fixes

* exit on Ctrl+C within seconds when the daemon is stuck ([9b50c2f](https://github.com/lavaux/notmuch-browser/commit/9b50c2fb68055492ce4f3165febf14bf8c67e1d9))

## [0.2.0-pre.5](https://github.com/lavaux/notmuch-browser/compare/v0.2.0-pre.4...v0.2.0-pre.5) (2026-12-28)

### Features

* add an app icon and an About dialog ([404bced](https://github.com/lavaux/notmuch-browser/commit/404bced11f5ff099a27489ebb8c45e931cdd18c8))

## [0.2.0-pre.4](https://github.com/lavaux/notmuch-browser/compare/v0.2.0-pre.3...v0.2.0-pre.4) (2026-12-28)

### Features

* read and tag mail through the mailpack library ([f49c1db](https://github.com/lavaux/notmuch-browser/commit/f49c1dbb6830ca88ca73a706ffeba6f12abcf30e))

## [0.2.0-pre.3](https://github.com/lavaux/notmuch-browser/compare/v0.2.0-pre.2...v0.2.0-pre.3) (2026-12-22)

### Features

* add a Slack mode beside the mailbox ([c1f9ed7](https://github.com/lavaux/notmuch-browser/commit/c1f9ed7b992ee9185ecc1288562264395f284eaa)), closes [#channel](https://github.com/lavaux/notmuch-browser/issues/channel)
* mark read or unread, flag from the stream, undo with z ([8286721](https://github.com/lavaux/notmuch-browser/commit/82867219bc1e9849341b9a36162cb069f1d53b09))
* show Slack DM partners by name from slack2notmuch's labels ([fb902ee](https://github.com/lavaux/notmuch-browser/commit/fb902ee5d57d31d626f56ce046381f128d3266e6))
* show Slack emoji shortcodes as emoji ([e95b392](https://github.com/lavaux/notmuch-browser/commit/e95b3923809561b7eb59c71d045b0b11e5c4afc8))
* show Slack group DMs by their people's names ([6099a94](https://github.com/lavaux/notmuch-browser/commit/6099a94398ba1adb62c141addb0c1c145ff1fef3)), closes [#general](https://github.com/lavaux/notmuch-browser/issues/general)
* show Slack mode as a message stream ([7c71b13](https://github.com/lavaux/notmuch-browser/commit/7c71b13ed8497848a567268b9dfaabef1ab0a8ca)), closes [#general](https://github.com/lavaux/notmuch-browser/issues/general) [#random](https://github.com/lavaux/notmuch-browser/issues/random)

### Bug Fixes

* open threads that hold a bounced or forwarded message ([5125e7d](https://github.com/lavaux/notmuch-browser/commit/5125e7d8c2d1aaade0d296eb7afa5dc8b904338c))

### Performance Improvements

* give tag writes their own slot and reads eight ([7cb1238](https://github.com/lavaux/notmuch-browser/commit/7cb123881b87c004fcd440cc4c31371f902b9d51))
* page the Slack stream by a time cursor, one show per page ([588bd49](https://github.com/lavaux/notmuch-browser/commit/588bd49d12482acecd298f35998063681460bd88))

## [0.2.0-pre.2](https://github.com/lavaux/notmuch-browser/compare/v0.2.0-pre.1...v0.2.0-pre.2) (2026-11-11)

### Bug Fixes

* decode non-UTF-8 notmuch output instead of crashing ([235aa88](https://github.com/lavaux/notmuch-browser/commit/235aa88287207aeb3c3744790a7a000875dcc7e4))

## [0.2.0-pre.1](https://github.com/lavaux/notmuch-browser/compare/v0.1.0...v0.2.0-pre.1) (2026-11-07)
