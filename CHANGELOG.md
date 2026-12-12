# Changelog

All notable changes to MoodleBridge are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.4.0] - 2026-12-12

### Added

- Explicit local, account/site/course-bound full-text knowledge indexing and offline search.
- Paginated local index metadata listing and confirmed single-snapshot logical removal.
- Optional owner-enabled live MCP retrieval by exact local index selection, without cached-text disclosure.

## [1.3.0] - 2026-12-12

### Added

- Bounded per-activity knowledge reading with source provenance and text digests.

- Advisory course module update hints through CLI and MCP. The result is not
  a complete change feed; sync continues to fetch fresh metadata.

## [1.2.1] - 2026-12-12

### Fixed

- Bind sync manifests to the authenticated account, reject ambiguous legacy
  ownership and concurrent sync writers, and preserve local files appearing
  or changing during downloads. New file publication cannot replace an existing file.

**Upgrade note:** Existing version 1 sync manifests do not identify their owner.
Version 1.2.1 refuses them rather than assigning ownership implicitly. Use a
new destination, or explicitly archive the old manifest and leave its existing
files unmanaged. See [sync recovery](docs/cli.md#sync). Do not run older and
newer sync versions against the same directory or edit it during sync.

## [1.2.0] - 2026-12-12

### Added

- Read-only lesson discovery and account-specific access status via CLI and MCP.

- Read-only glossary discovery and paginated definition browsing via CLI and MCP.

- Read-only book chapter navigation and selected chapter text via CLI and MCP.
  Uses the existing course-contents and authenticated file APIs.

## [1.1.0] - 2026-12-12

### Added

- Local iCalendar export of upcoming deadlines with stable scoped event IDs.

## [1.0.0] - 2026-12-09

First public release.

### Added

- Command-line interface with 25 commands for courses, contents, files,
  deadlines, assignments, submission status, grades, quizzes, announcements,
  forums, pages and notifications. Every command supports `--json`.
- Read-only MCP server (`moodlebridge mcp`) with 17 tools for AI assistants.
- Sign-in methods:
  - browser single sign-on through `admin/tool/mobile/launch.php`
  - username and password
  - an existing token
- Token storage in the operating system's credential store, with
  `MOODLEBRIDGE_TOKEN_<SITE>` as an override for headless use.
- Several sites, each identified by a canonical HTTPS URL and bound to the
  user ID recorded at login.
- Non-destructive course sync with a manifest. It never deletes files and
  never overwrites local changes.
- TLS verification against the operating system's trust store.
- Text extraction from PDF, HTML and plain-text course files. Text hidden from
  view in HTML is dropped.
- `doctor` command that reports which features a site offers.
- Unit tests with an in-memory fake Moodle.
- Integration tests against real Moodle 4.5 LTS and 5.3 sites in Docker.

[1.4.0]: https://github.com/bassemzouari/MoodleBridge/releases/tag/v1.4.0
[1.3.0]: https://github.com/bassemzouari/MoodleBridge/releases/tag/v1.3.0
[1.2.1]: https://github.com/bassemzouari/MoodleBridge/releases/tag/v1.2.1
[1.2.0]: https://github.com/bassemzouari/MoodleBridge/releases/tag/v1.2.0
[1.1.0]: https://github.com/bassemzouari/MoodleBridge/releases/tag/v1.1.0
[1.0.0]: https://github.com/bassemzouari/MoodleBridge/releases/tag/v1.0.0
