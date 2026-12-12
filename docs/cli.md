# CLI reference

```text
moodlebridge [-s SITE] [--json] [--config PATH] COMMAND [options]
```

The global options can also come after the command:
`moodlebridge courses --json --site uni`.

| Option | Meaning |
| --- | --- |
| `-s`, `--site NAME` | Use this configured site instead of the default |
| `--json` | Print machine-readable JSON on standard output. Errors go to standard error as JSON. |
| `--config PATH` | Use another configuration file |
| `--version` | Print the version |

`COURSE` arguments accept a course ID, a short name or a unique part of the
full name. Use `moodlebridge COMMAND --help` for every option.

## Sites and login

| Command | Description |
| --- | --- |
| `site add NAME URL [--default] [--ca-file PEM] [--no-check]` | Register a site. By default, MoodleBridge contacts the site first to confirm it works. |
| `site list` | List configured sites |
| `site default NAME` | Set the default site |
| `site remove NAME` | Remove a site and its stored token |
| `login [--method browser\|password\|token] [--username U] [--no-browser]` | Sign in and store a token ([authentication](authentication.md)) |
| `logout` | Delete the stored token |
| `whoami` | Show the account and site behind the token |
| `doctor` | Show the site version and the features available to your token |

## Courses and content

| Command | Description |
| --- | --- |
| `courses [--all]` | Enrolled courses. `--all` includes hidden courses. |
| `search TEXT [--page N]` | Search the course catalogue |
| `contents COURSE` | Sections and activities, with dates |
| `updates COURSE --since UNIX_SECONDS` | Advisory module update hints (not a complete change feed) |
| `files COURSE` | Downloadable files with their URLs |
| `pages COURSE [--module ID]` | List pages, or print one page as text |
| `books COURSE [--module ID] [--chapter ID]` | List book chapters or read a selected chapter. |
| `glossaries COURSE [--glossary ID] [--letter LETTER] [--page N]` | List glossaries or browse a bounded page of entries. |
| `lessons COURSE [--lesson ID]` | List lesson metadata or inspect access status. |
| `read URL` | Print the text of a course file (PDF, HTML or plain text) |
| `download URL [-o DIR] [--force]` | Save one file |
| `sync COURSE DIR [--dry-run]` | Mirror all course files into a folder (see below) |

### Books

`moodlebridge books ALG` lists visible books and their ordered chapter IDs.
`moodlebridge books ALG --module 80 --chapter 501` reads one selected chapter
(use the actual IDs from the listing). The listing does not download chapter
bodies. Hidden chapters are excluded, even if a more privileged token can
access them. Invalid visibility or structure data produces an error.
Chapter text is extracted as inert plain text, with a 2 MB
download bound and a 100,000-character extraction bound. Embedded media is
not downloaded. No new Moodle web-service function is required. The MCP
tool `moodle_books` exposes the same read-only capability.

### Glossaries

Use `moodlebridge glossaries NET` to discover glossary IDs, then
`moodlebridge glossaries NET --glossary 61` to browse entries. Each page
contains at most 20 entries. Use `--page N` (zero-based, 0-500) and
`--letter A`, `--letter SPECIAL` or `--letter ALL` (default) if the
glossary enables the corresponding mode. The server reports the matching
count; pagination is not a consistent snapshot if entries change.
A true JSON/MCP `truncated` flag (or CLI notice) means more results were
reported but cannot be paged safely; refine the letter filter.
Definitions are inert plain text, bounded to 20,000 characters per entry.
Approved entries and the user's own pending entries may be returned.
Other unapproved entries, author IDs, ratings, comments and attachments
are not exposed. The tool does not approve, add or modify entries.

### Lessons

Use `moodlebridge lessons NET` to discover lesson IDs, then
`moodlebridge lessons NET --lesson 71` to inspect the selected lesson's
account-specific access restrictions and recorded attempt count. Optional
metadata (introduction, practice flag and time limit) may be absent when
Moodle does not expose it; JSON uses null rather than guessing. A time
limit of zero means no configured time limit. No reported restrictions
does not guarantee that a later attempt will be permitted. The command
does not start, resume or finish attempts, mark completion, submit answers,
download lesson pages or expose raw answers, passwords or scoring data.

## Work and grades

| Command | Description |
| --- | --- |
| `deadlines [--days N] [-c COURSE]` | Upcoming items from the timeline (at most 400). Overdue items are included for 7 days. |
| `calendar FILE [--days N] [-c COURSE]` | Export upcoming deadlines to a new local iCalendar file. |
| `assignments [-c COURSE]` | Assignments with due dates |
| `submission ASSIGNMENT_ID` | Your submission status, grade and feedback |
| `quizzes [-c COURSE]` | Quizzes with open and close times |
| `grades [-c COURSE]` | Grade overview, or one course's grade report |

### Calendar export

`moodlebridge calendar deadlines.ics --days 30` exports a snapshot of the
same bounded deadline source as the timeline, without requesting overdue
items. The timeline route collects at most 400 events before the optional
course filter; this is not a complete institutional calendar.
Use `-c COURSE` to limit the export to one course. Events contain the activity
name, course name and UTC deadline, as one-minute transparent events that
are not intended to reserve busy time. The explicit duration preserves the
start time in calendar applications that reinterpret zero-duration events.
The export does not add remote URLs or raw account IDs to the event fields.
Event identifiers are deterministic hashes scoped to the site and authenticated
account. They are pseudonymous, not anonymous. If the site switches between
timeline and activity fallback, event identifiers may change. The file is not a live subscription; repeated
imports and removal of old events depend on the calendar application.

The destination directory must already exist. Existing files are never
overwritten. The complete file is staged before publication (POSIX requires
hard-link support); abrupt termination may leave a temporary .part file.
No file is created if no deadlines are returned. Exported course and
activity names may be private: choose a private destination and
only import into a calendar you are authorized to share. `--json` returns the
output path and event count, not the contents (path is null for zero events).

## Communication

| Command | Description |
| --- | --- |
| `announcements COURSE [--limit N]` | Recent announcements, newest first |
| `forums COURSE` | A course's forums |
| `discussions FORUM_ID [--page N]` | Discussions in a forum |
| `discussion DISCUSSION_ID` | All posts of a discussion |
| `notifications [--limit N]` | Recent notifications |

## AI assistants

| Command | Description |
| --- | --- |
| `mcp` | Run the MCP server on stdio ([MCP server](mcp.md)) |
| `mcp-config` | Print a client configuration snippet |

## Knowledge sources

Use the current course contents and book listings to select a module and, if
needed, a chapter or file path. Examples (replace IDs and paths with your
actual selections):

```bash
moodlebridge knowledge ALG --module 24 --json
moodlebridge knowledge NET --module 80 --chapter 501 --json
moodlebridge knowledge ALG --module 21 --file /intro.txt --json
```

One source is returned with site/course/module/selector provenance, a stable
source ID, retrieval time, available modification time, an activity link and
a SHA-256 digest of the returned text (not the original file). The output is
limited to 50,000 characters; file downloads are limited to 8 MiB. Extraction
is best-effort, not a guarantee of complete or faithful text (e.g. scanned
PDFs, existing parser limits). `text_capped` indicates clipping by this
reader's output cap; false does not imply complete extraction. The existing
page API fetches page records for the course and returns only the selected
page through this reader. No raw authenticated file URL is projected as
metadata. Source text remains untrusted and may itself contain sensitive data
or links; do not redistribute it without permission. The same read-only
operation is available through `moodle_knowledge`. No cache, bulk export,
assessment pages, lesson pages, glossary entries, forums or external link
fetching is included in this initial reader.

## Local knowledge index

This opt-in CLI feature stores selected authorized course sources in an explicit
SQLite database. Use an existing private local directory, not a shared or
cloud-synced folder. For example (substitute actual IDs and paths):

```bash
moodlebridge index-add ALG ./alg.sqlite --module 21 --file /intro.txt
moodlebridge index-search 101 ./alg.sqlite "sorted"
```

Ingestion performs a fresh Moodle read and transactionally updates a source
by its stable ID. Only the latest stored snapshot of each source is retained;
there is no version history. A database is bound to the authenticated site, account and
course; mismatched, unsupported or corrupt indexes are refused. The local
search uses the configured account ID and numeric course ID, with no network
request, and cannot establish current authorization. Results are historical
snapshots with source links, retrieval timestamps, text digests and bounded
snippets. The JSON flag `current_access_verified` is always false.

Search combines 1-16 literal words with AND (up to 256 characters), not raw
FTS syntax. Up to 20 results, 1000 sources per index and the knowledge reader's
existing extraction limits apply. SQLite FTS5 support is required; no new
package dependency or automatic ingestion. The index is not encrypted, and
its account binding is a consistency check, not an OS access-control boundary.
Search results and indexed data may be sensitive, stale and untrusted. Keep
the directory private, do not edit the database or use it from an untrusted
directory, and do not share it. Deleting a database and its SQLite sidecars
after all users close it removes the local index, but is not secure erasure
of backups or storage remnants. A failed initialization may leave an empty
file; preserve it and choose a new destination. No MCP cache search is exposed. Optional live retrieval by exact selection is documented in [MCP](mcp.md).

Use `index-list` to inspect the latest stored source metadata without
retrieving document bodies or contacting Moodle. Results are ordered by source
ID; pass `--offset` and `--limit` (1-20) to page through the list. Pages are
not a consistent snapshot across separate commands if the index changes.

```bash
moodlebridge index-list 101 ./alg.sqlite --json
moodlebridge index-remove 101 ./alg.sqlite SOURCE_ID --snapshot-token SNAPSHOT_TOKEN --confirm
```

Replace the placeholders with the exact ID and snapshot token returned by listing. The token fingerprints the
listed metadata and returned-text digest, including the retrieval timestamp.
Removal requires explicit confirmation, rejects a changed snapshot, and
transactionally deletes the selected metadata and searchable document. It
does not delete Moodle content or synchronized files. There is no bulk
removal, and logical removal is not secure erasure: database pages, journal
files, filesystem history and backups may retain earlier content. A subsequent
explicit ingestion can restore a removed source. All operations remain
account/site/course-bound; offline operations do not verify current access.

## Course update hints

`moodlebridge updates ALG --since 1700000000` asks Moodle for changes
reported by its module callbacks since a nonnegative Unix timestamp in seconds.
It requests configuration and file-area signals, returns only module IDs and
a warning count, and never claims a complete feed (`complete: false`).
An empty response does not prove that the course is unchanged. File removal,
renames, access changes, timestamp granularity and plugin behavior can make
the signal incomplete. There is no cursor, cached authorization or automatic
skip; actual sync still retrieves fresh course contents. The same advisory
query is available through `moodle_course_updates`.

## Sync

`sync` mirrors a course into a folder:

```text
Algorithms/
├── .moodlebridge-sync.json
├── 00 General/
│   └── syllabus.pdf
└── 01 Week 1/
    ├── slides.pdf                      single-file resource
    └── Exercise sheets/                folder activity
        ├── sheet1.pdf
        └── solutions/sheet1-solution.pdf
```

The manifest `.moodlebridge-sync.json` records what MoodleBridge downloaded.
Each file gets one of these outcomes:

| Outcome | Meaning |
| --- | --- |
| `new` | The file was downloaded for the first time |
| `updated` | The file changed on Moodle and your copy was unchanged, so it was replaced |
| `restored` | You deleted a synced file, so it was downloaded again |
| `unchanged` | Nothing to do |
| `kept` | Your local file differs from what was synced, or existed before, so it was left alone |
| `skipped` | The file is larger than the size limit (512 MB) |
| `failed` | The download failed. The command exits with an error after finishing the others. |

Files are never deleted when they disappear from Moodle. A folder is bound to
one site, course and authenticated account (manifest version 2).
Version 1 manifests lack account ownership and are refused, including for dry
runs. Use a fresh destination, or explicitly archive the old manifest outside
the destination and keep the existing files as unmanaged local files. They
will not be automatically adopted or overwritten. Keep the archived manifest
as a recovery record.

A destination lock prevents simultaneous MoodleBridge sync writers. If an
interrupted run leaves `.moodlebridge-sync.lock`, remove it only after
confirming no sync is active. Dry runs do not create a lock or manifest.
New and restored files use atomic no-overwrite publication (hard links on
POSIX; filesystems without support fail safely). Existing managed files are
hashed again after download, before replacement. Do not edit the destination
during sync: external editors do not honor the lock and there remains a small
check/replace race. Use a trusted local directory, not an actively shared
or externally modified folder. Names are sanitized for Windows, macOS and Linux.

## Configuration

Sites are stored in a small TOML file:

| Platform | Default location |
| --- | --- |
| Windows | `%APPDATA%\MoodleBridge\config.toml` |
| macOS | `~/Library/Application Support/MoodleBridge/config.toml` |
| Linux | `$XDG_CONFIG_HOME/moodlebridge/config.toml` (default `~/.config/...`) |

Override the location with `--config` or the `MOODLEBRIDGE_CONFIG` environment
variable.

```toml
# MoodleBridge configuration. Tokens are stored in the system keyring.

default_site = "uni"

[sites.uni]
url = "https://moodle.example.org"
user_id = 1234
```

`user_id` is recorded at login and checked on every connection. `ca_file`
(optional) points to a PEM file with a private certificate authority.

| Environment variable | Purpose |
| --- | --- |
| `MOODLEBRIDGE_CONFIG` | Configuration file path |
| `MOODLEBRIDGE_TOKEN_<SITE>` | Token for a site, overriding the keyring. For example, `MOODLEBRIDGE_TOKEN_UNI`; hyphens in site names become underscores. |

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Success |
| 1 | General error, such as configuration, an invalid argument or an incomplete sync |
| 2 | Invalid command line |
| 3 | Authentication failed or the token expired. Run `moodlebridge login`. |
| 4 | Access denied by Moodle |
| 5 | Not supported: the site does not offer this feature, or a file type cannot be read |
| 6 | Network or TLS error |
| 130 | Interrupted |

With `--json`, errors are printed to standard error as
`{"error": "<code>", "message": "..."}`.
