# Architecture

MoodleBridge is a small, layered Python package. Each layer has one job and is
tested on its own; the CLI and the MCP server are thin front ends over the same
client.

```mermaid
flowchart LR
    subgraph Front ends
        CLI[cli.py<br/>argparse commands]
        MCP[mcp_server.py<br/>20 read-only tools]
    end
    subgraph Core
        APP[app.py<br/>site + token → client]
        CLIENT[client.py<br/>MoodleClient, allow-list,<br/>typed records]
        SYNC[sync.py<br/>course mirror + manifest]
        DOCS[documents.py / text.py<br/>PDF, HTML → text]
    end
    subgraph Infrastructure
        AUTH[auth.py<br/>browser, password, token login]
        CFG[config.py<br/>TOML site registry]
        CRED[credentials.py<br/>OS keyring]
        URL[siteurl.py<br/>canonical HTTPS URLs,<br/>file URL validation]
        HTTP[transport.py<br/>httpx, retries,<br/>redaction, limits]
    end
    CLI --> APP & SYNC & AUTH
    MCP --> APP & DOCS
    APP --> CFG & CRED & CLIENT
    SYNC --> CLIENT
    CLIENT --> HTTP & URL
    AUTH --> HTTP & URL
    HTTP --> Moodle[(Moodle<br/>webservice/rest/server.php<br/>webservice/pluginfile.php)]
```

## Modules

| Module | Responsibility |
| --- | --- |
| `siteurl.py` | `BaseURL`, the canonical form of a site address, and the validation and rewriting of file URLs. All security decisions about URLs live here. |
| `config.py` | The TOML file listing configured sites (name, URL, user ID, optional CA file). Written atomically, never contains secrets. |
| `credentials.py` | Token storage in the OS keyring, the `MOODLEBRIDGE_TOKEN_<SITE>` override and token format checks. |
| `transport.py` | One `httpx.Client` per site: TLS, no redirects, no proxies from the environment, bounded retries, Moodle error classification, bounded and streamed downloads, log redaction. |
| `client.py` | `MoodleClient`: the allow-list of web service functions, the site identity check, and one method per feature returning frozen dataclasses from `models.py`. Responses are parsed defensively; unexpected shapes become `ProtocolError`s. |
| `auth.py` | The three login methods and the public site probe. |
| `sync.py` | Plans a folder layout from course contents and mirrors files with a manifest, with account-bound manifests, exclusive sync writers and checked updates. |
| `documents.py`, `text.py` | Text extraction from PDF (pypdf), HTML and plain text, with size limits. |
| `app.py` | Glue: opens a client for a configured site and resolves course references. |
| `cli.py`, `mcp_server.py` | Front ends. They format records and map errors to exit codes or MCP tool errors. |
| `errors.py` | One exception hierarchy with stable error codes used by both front ends. |

## Design decisions

**Mobile web service instead of scraping.** The `moodle_mobile_app` service is
stable, versioned, enabled at most institutions and returns structured data.
Scraping HTML would break with every theme and require session cookies.

**Read-only allow-list.** The client refuses to call any function not in
`FUNCTIONS`. Write features would need a separate, explicit design (see
[ROADMAP](../ROADMAP.md)), not a flag.

**Identity binding.** A token is bound to a canonical site URL and a user ID.
The first call on every connection re-checks both, which turns a whole class of
mistakes (wrong site, copied token, changed account) into a clear error.

**Typed records.** Moodle responses are converted into small frozen
dataclasses. Both front ends serialize these records, so the CLI's `--json`
output and the MCP tool results have the same, documented shape, and there is no
place where a raw response (or a token) could leak through.

**Synchronous core.** The client is synchronous and simple to test with
`httpx.MockTransport`. The MCP SDK runs synchronous tools in worker threads, so
there is no need for async code in the core.

**Graceful degradation.** Sites differ. The client checks the functions a site
offers (`site_info.functions`) and reports `function_unavailable` for the
affected feature only. Deadlines fall back from the timeline API to assignment
and quiz dates.

## Testing

- `tests/fakemoodle.py` is an in-memory Moodle that implements every function
  MoodleBridge uses, plus the file, token and public-config endpoints. Unit tests
  run the real client, CLI and MCP server against it without network access.
- `tests/integration/` runs the same features against real Moodle 4.5 and 5.3
  sites created by `integration/lab.py` (see [development](development.md)).
