# MCP server

`moodlebridge mcp` runs a [Model Context Protocol](https://modelcontextprotocol.io)
server over stdio. MCP clients such as Claude Desktop, Claude Code and VS Code
start it on demand; it uses the sites and tokens you configured with the CLI.

Sign in with the CLI first (`moodlebridge login`). The server itself cannot log
in, so an assistant never handles your password or token.

## Client setup

Use the absolute path of the `moodlebridge` executable if your MCP client does
not inherit your shell's `PATH`. `moodlebridge mcp-config` prints a ready-made
snippet with that path.

### Claude Code

```console
claude mcp add --scope user moodle -- moodlebridge mcp
```

### Claude Desktop

Add the server to `claude_desktop_config.json` (*Settings → Developer → Edit
Config*), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "moodle": {
      "command": "moodlebridge",
      "args": ["mcp"]
    }
  }
}
```

### VS Code

Add to `.vscode/mcp.json` in a workspace, or to your user MCP configuration
(*MCP: Open User Configuration*):

```json
{
  "servers": {
    "moodle": {
      "type": "stdio",
      "command": "moodlebridge",
      "args": ["mcp"]
    }
  }
}
```

### Other clients

Any MCP client that can launch a stdio server works: run `moodlebridge mcp`.

### Limiting the server to one site

With several configured sites, every tool takes an optional `site` argument.
To expose only one site, start the server with `moodlebridge --site uni mcp`
(`moodlebridge --site uni mcp-config` prints the matching snippet).

## Tools

All tools are read-only and annotated with `readOnlyHint: true` and
`destructiveHint: false`. Results are JSON objects built from the same records
as the CLI's `--json` output (for example, a course or a deadline has the same
fields in both).

| Tool | Purpose |
| --- | --- |
| `moodle_sites` | Configured sites and the default site |
| `moodle_whoami` | The account and site behind the stored token |
| `moodle_courses` | Enrolled courses with IDs, dates and progress |
| `moodle_search_courses` | Search the site's course catalogue |
| `moodle_course_contents` | Sections, activities, dates, links and file URLs of a course |
| `moodle_course_updates` | Advisory module update hints since a Unix timestamp; not a complete feed |
| `moodle_knowledge` | Read one selected page, book chapter or resource/folder file with source provenance |
| `moodle_deadlines` | Upcoming and recently overdue items from the timeline |
| `moodle_assignments` | Assignments with descriptions and dates |
| `moodle_submission_status` | Your submission status, grade and feedback for one assignment |
| `moodle_grades` | Grade overview, or the grade items of one course |
| `moodle_quizzes` | Quizzes with open and close times, time limits and attempts |
| `moodle_announcements` | Recent announcements of a course |
| `moodle_forums` | Forums of a course |
| `moodle_forum_discussions` | Discussions in a forum |
| `moodle_discussion_posts` | All posts of one discussion |
| `moodle_pages` | A course's pages, or the text of one page |
| `moodle_books` | List visible books and chapter headings; read a selected chapter with module and chapter IDs |
| `moodle_glossaries` | List course glossaries or browse a page of entries |
| `moodle_lessons` | List lessons or inspect account-specific access status without starting an attempt |
| `moodle_notifications` | Recent notifications and the unread count |
| `moodle_file_text` | Text of a course file (PDF, HTML or plain text) from the configured site |

## Things to try

- "What do I have to hand in this week?"
- "Summarize the last three announcements in Computer Networks."
- "Which assignments in Algorithms have feedback, and what did it say?"
- "Read the week 3 slides and make me ten practice questions."

## Safety notes

Course content (announcements, posts, pages, files) is written by other people
and can contain text that tries to steer an AI assistant. The server tells the
model to treat all returned content as data, and none of its tools can change
anything. Still, be careful when the same assistant also has tools that can
send messages or publish data, and review such tool calls before approving
them. See the [security model](security.md#prompt-injection-through-course-content).

## Troubleshooting

- **`not_logged_in`**: run `moodlebridge login` in a terminal.
- **The client cannot find `moodlebridge`**: use the absolute path printed by
  `moodlebridge mcp-config`.
- **`function_unavailable`**: your site does not offer that feature to the
  mobile app; `moodlebridge doctor` lists what is available.
- **Logs**: MCP clients show the server's standard error output in their logs
  (Claude Desktop: *Settings → Developer*). MoodleBridge never logs tokens.

## Optional live retrieval from a local index

By default, the server exposes no index tools. The owner can explicitly enable
one additional read-only tool for a single existing index, site and course:

```bash
moodlebridge --site uni mcp --index /private/alg.sqlite --index-course 101
```

Replace the alias, absolute path and course ID with your own selections. The
index must match the configured account and course. This startup option is
not added automatically to MCP client configurations; it is not a new Moodle
permission. Normal Moodle tools retain their existing site scope.

Use the local `index-list` command to select a source ID and snapshot token,
then explicitly provide both to the assistant for `moodle_index_source`.
The tool accepts no path, course, URL, query or arbitrary selector. It verifies
the selected metadata token and opens a new authenticated Moodle client for
each read. It returns only the current selected source with live provenance,
or fails if access, identity, selection or scope cannot be verified. Live text
may differ from the snapshot. No cached text, snippets or index listing are
returned, no index update occurs, and no fallback to cached data exists.
The local index selection is checked at lookup time, not held locked across
the network operation. This is not a guarantee of continued access after the
request. The existing trusted-private-directory requirements apply.
