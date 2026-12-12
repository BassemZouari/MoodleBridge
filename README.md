# MoodleBridge

[![CI](https://github.com/bassemzouari/MoodleBridge/actions/workflows/ci.yml/badge.svg)](https://github.com/bassemzouari/MoodleBridge/actions/workflows/ci.yml) [![Moodle integration](https://github.com/bassemzouari/MoodleBridge/actions/workflows/integration.yml/badge.svg)](https://github.com/bassemzouari/MoodleBridge/actions/workflows/integration.yml) [![Python 3.12 | 3.13 | 3.14](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)](pyproject.toml) [![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Read-only access to your Moodle courses from the terminal and from AI assistants.**

MoodleBridge signs in to a Moodle site with the same official mechanism the
Moodle mobile app uses. From the command line, or through a
[Model Context Protocol](https://modelcontextprotocol.io) server for Claude,
VS Code and other MCP clients, you can:

- list deadlines and export them to a local iCalendar file
- read announcements, forum posts, course pages, book chapters and glossary entries
- inspect lesson access status without starting an attempt
- check grades and feedback
- extract text from course PDFs
- optionally index selected course sources locally and search historical snapshots
- mirror a course's files to a folder

[Install v1.3.0](#install) · [MCP setup](docs/mcp.md) · [Release files](https://github.com/bassemzouari/MoodleBridge/releases/tag/v1.3.0)

## Install

MoodleBridge needs Python 3.12 or newer. Install it as a standalone command
with [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/):

```console
uv tool install git+https://github.com/bassemzouari/MoodleBridge@v1.3.0
# or
pipx install git+https://github.com/bassemzouari/MoodleBridge@v1.3.0
```

Every [GitHub release](https://github.com/bassemzouari/MoodleBridge/releases)
also includes a wheel and a source archive.

## Quick start

```console
moodlebridge site add uni https://moodle.example.org   # checks the site and its login method
moodlebridge login                                     # browser SSO, password or token
moodlebridge doctor                                    # shows which features your site offers
moodlebridge courses
moodlebridge deadlines --days 7
moodlebridge calendar deadlines.ics --days 30
moodlebridge books ALG
moodlebridge glossaries ALG
moodlebridge lessons ALG
moodlebridge announcements ALG
moodlebridge files ALG
moodlebridge read <file URL from 'files'>              # prints a PDF, HTML or text file as text
```

You can refer to a course by its ID, its short name or a unique part of its
name. Add `--json` to any command for machine-readable output.
For more, see [Getting started](docs/getting-started.md) and the
[CLI reference](docs/cli.md).

## Example CLI output

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/readme/moodle-cli-demo-final.png">
  <img src="docs/assets/readme/moodle-cli-demo.gif" alt="MoodleBridge v1.0.0 synthetic CLI output: two courses, Exercise 1 graded 18 out of 20, and three course files." width="648">
</picture>

~~~console
moodlebridge courses
moodlebridge grades -c ALG
moodlebridge files ALG
~~~

*Actual v1.0.0 CLI results against the project's [offline synthetic Moodle fixture](tests/fakemoodle.py). Selected fields, file URLs omitted, edited frame pacing. No real account data or timing benchmark.* [Static final result](docs/assets/readme/moodle-cli-demo-final.png)

<details>
<summary>More CLI examples (illustrative)</summary>

Illustrative course names and results; actual output depends on your Moodle site.

```console
$ moodlebridge deadlines
DUE                    COURSE                          ITEM        ACTION
---------------------  ------------------------------  ----------  ----------------
Sat 12 Dec 2026 07:53  Algorithms and Data Structures  Exercise 1  Add submission
Mon 14 Dec 2026 07:53  Computer Networks               Quiz 1      Attempt quiz now

$ moodlebridge grades -c ALG
ITEM          GRADE  RANGE  PERCENT
------------  -----  -----  -------
Exercise 0    18.00  0–20   90.00 %
Course total  18.00  0–20   90.00 %

$ moodlebridge sync ALG ~/Courses/Algorithms
  new       00 General/syllabus.txt
  new       01 Week 1/Week 1 slides/slides.txt
  new       01 Week 1/Week 1 slides/more/extra.txt

3 downloaded (130 B), 0 unchanged, 0 kept, 0 skipped or failed
```

</details>

## Integration model

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/overview-dark.svg">
  <img src="docs/assets/readme/overview-light.svg" alt="Terminal CLI and read-only MCP server share MoodleBridge client logic. The client uses allow-listed functions through HTTPS to the Moodle mobile web service. Login stays outside MCP, and stored tokens use the operating system credential store.">
</picture>

The CLI and MCP server share the same read-only client. See [Architecture](docs/architecture.md) for the full module graph.

## Why MoodleBridge

- **Works with standard Moodle sites.** It needs only the *mobile web service*,
  which most universities enable for the official app. There is no plugin to
  install, no admin rights needed and no scraping.
- **Works with single sign-on.** Browser login supports SSO and MFA. You can
  also use a username and password or an existing token.
- **Read-only by design.** It can call only 20 allow-listed Moodle functions.
  No code path submits, posts, enrols or edits anything.
- **Safe to use with AI assistants.**
  - Tokens stay in your operating system's credential store and never reach the model.
  - The MCP server cannot log in.
  - Course content is passed to the model as untrusted data.
- **Careful with your files.** `sync` never deletes anything and never
  overwrites a file you changed locally.
- **Tested against real Moodle.** CI checks every change against freshly
  installed Moodle 4.5 LTS and 5.3 sites, on top of more than 190 unit tests.

## Use it from an AI assistant

`moodlebridge mcp` runs an MCP server on stdio with 22 read-only tools. They
cover courses, contents, deadlines, assignments, submission status, grades,
quizzes, announcements, forums, pages, books, glossaries, lessons, notifications and file text.

```console
claude mcp add --scope user moodle -- moodlebridge mcp   # Claude Code
moodlebridge mcp-config                                  # JSON snippet for Claude Desktop and others
```

Then ask, for example: *"What is due this week, and what did the lecturer
announce in Algorithms?"* [MCP setup](docs/mcp.md) covers Claude Desktop,
VS Code and other clients.

## Security model in brief

| Concern | What MoodleBridge does |
| --- | --- |
| Token storage | Uses the OS keyring: Windows Credential Manager, macOS Keychain or Secret Service. There is no plaintext fallback. |
| Wrong site or phishing | Accepts HTTPS only and canonicalizes the site URL exactly. Never follows redirects. Checks the site and account identity on every connection. |
| Token leakage | Sends tokens in POST bodies, redacts them from logs and errors, and never returns them to the AI model. |
| File URLs | Downloads only files from the configured site. Any other URL is refused before a request is made. |
| Prompt injection | The server instructions mark course content as untrusted data, and no tool can change anything. |
| Your files | Sync uses account-bound manifests, no-overwrite creation and rechecks managed files before updates. Avoid editing the destination during sync. |

The full [security model](docs/security.md) has the details.
[SECURITY.md](SECURITY.md) explains how to report a vulnerability.

## What it does not do

MoodleBridge is read-only and built for students. It cannot submit
assignments, post to forums, take quizzes, enrol you in courses or grade work.
Teacher features are on the [roadmap](ROADMAP.md) as an explicit, opt-in mode.

## Documentation

- [Getting started](docs/getting-started.md): install, add a site, sign in
- [Authentication](docs/authentication.md): browser SSO, password, token, and notes for administrators
- [CLI reference](docs/cli.md), including [configuration](docs/cli.md#configuration)
- [MCP server](docs/mcp.md): client setup and the tool list
- [Security model](docs/security.md)
- [Architecture](docs/architecture.md)
- [Moodle compatibility](docs/compatibility.md): required web service functions and tested versions
- [Development](docs/development.md): tests, the real-Moodle lab and releases

## Contributing

Bug reports, compatibility reports from other Moodle sites and pull requests
are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## License

[MIT](LICENSE). MoodleBridge is an independent project. It is not affiliated
with or endorsed by Moodle Pty Ltd. Moodle™ is a registered trademark of
Moodle Pty Ltd.
