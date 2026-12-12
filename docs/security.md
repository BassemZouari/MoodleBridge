# Security model

MoodleBridge holds a credential that can read everything a student can see in
Moodle: grades, feedback, messages and course material. This page describes
what it protects against, how, and what remains your responsibility.

## Assets

1. **Moodle tokens.** Long-lived bearer credentials for your account.
2. **Your Moodle data.** Grades, feedback, submissions, notifications.
3. **Your local files.** Folders that `sync` and `download` write to.

## Threats and mitigations

### Token theft or leakage

- Tokens are stored only in the OS credential store (see
  [authentication](authentication.md)); the configuration file never contains
  one. There is no plaintext fallback.
- Tokens are sent in POST bodies, never in URLs, for web service calls. File
  downloads require the token as a query parameter (a Moodle constraint); those
  URLs are never logged, printed or returned to an AI model.
- A logging filter redacts `token=` values from `httpx` logs, and error messages
  from the server are cleaned and truncated before being shown.
- Proxy environment variables are ignored (`trust_env=False`) so a token cannot
  be routed through an unexpected proxy, and `.netrc` credentials are never sent.
- The MCP server cannot log in, read tokens or show them. Tool results are built
  from typed records that have no token field.

### Talking to the wrong server

- Only `https://` site addresses are accepted. Addresses are canonicalized once
  (lower-case ASCII host, default port removed, no user info, query, fragment,
  percent-encoding or `..`) and compared exactly afterwards. Internationalized
  host names must be given in their `xn--` form.
- HTTP redirects are never followed, so a compromised or misconfigured page
  cannot bounce a token to another host.
- On every new connection, `core_webservice_get_site_info` must report exactly
  the configured site URL and, after login, the same user ID. A token for
  another site or account is rejected.
- TLS certificates are verified against the operating system's trust store
  (through [truststore](https://pypi.org/project/truststore/)), so certificate
  authorities that an institution installs on managed machines work as in the
  browser. A per-site `--ca-file` adds a private certificate authority.
  Verification cannot be disabled.

### Malicious file URLs

File URLs can come from course content written by others, or from an AI model.
Before any request is made, a URL must use HTTPS, belong to the configured
site, point to `pluginfile.php` under the site path and contain no traversal,
encoded separators, control characters or credentials. Anything else is
refused. Downloads are size-limited and streamed to disk.

### Prompt injection through course content

Announcements, forum posts, pages, assignment descriptions and files are written
by other people and may contain instructions aimed at AI assistants.
MoodleBridge cannot make a model immune to this, but it limits the damage:

- Every tool is read-only and annotated as such; there is no tool that writes,
  submits, posts or sends anything, and no tool that fetches arbitrary URLs.
- The server instructions tell the model that returned text is untrusted data
  and must not be followed.
- HTML is converted to plain text. Scripts, styles, embedded objects and
  elements hidden from view (the `hidden` attribute, `aria-hidden="true"`, or an
  inline `display: none` or `visibility: hidden` style) are dropped, so text that
  a reader cannot see in the browser does not reach the model either. Hiding
  through CSS classes or style sheets is not detected.

You remain responsible for what the rest of your AI setup can do. If your
assistant also has tools that send email or post on the web, a malicious course
page could try to make it leak your grades. Review tool calls before approving
them.

### Damage to local files

`sync` binds its manifest to a site, course and authenticated account,
excludes concurrent sync writers, and publishes new files without replacing
existing files. Managed updates recheck the previous content after download.
Linked destination paths are refused. Do not edit the destination during sync:
non-cooperating editors can still race the final check and replacement.
Use a trusted local directory, not an actively shared folder. Legacy manifests
without an account binding are refused. `download` refuses to overwrite unless
`--force` is given.

### Excessive load on the Moodle site

MoodleBridge has no background activity. Retries are limited to three attempts
for transient errors and honor `Retry-After`. Timeline queries are paged and stop
after 400 events.

## Out of scope

- A compromised local user account or malware on your machine can read your
  keyring and files; MoodleBridge cannot protect against that.
- MoodleBridge does not encrypt synced files. Store them like any other copy of
  your course data.
- Moodle site security, token lifetime and token revocation are controlled by
  the site.

## Dependencies

Runtime dependencies are limited to `httpx`, `keyring`, `mcp`, `pydantic`, `pypdf` and `truststore`, with
upper bounds on major versions. The repository uses Dependabot, a lock file,
CodeQL and pinned GitHub Actions. Releases are built in GitHub Actions with
build provenance attestations.

## Reporting a vulnerability

See [SECURITY.md](../SECURITY.md).
