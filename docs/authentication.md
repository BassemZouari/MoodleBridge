# Authentication

MoodleBridge talks to Moodle's REST web service with a personal token for the
`moodle_mobile_app` service: the same token the official Moodle app uses. A
token grants the same read access you have in the browser, so MoodleBridge
treats it like a password.

```console
moodlebridge login              # uses the method your site recommends
moodlebridge login --method browser|password|token
moodlebridge logout             # deletes the stored token
```

Before storing a token, `login` verifies it against the site and records your
Moodle user ID. Every later connection checks that the token still belongs to
the same site and the same account.

## Methods

### Browser (single sign-on)

Recommended for universities with SSO (Shibboleth, SAML, OAuth 2, CAS) and MFA.

1. MoodleBridge opens `https://<site>/admin/tool/mobile/launch.php` with a random
   one-time *passport*, the official entry point for app sign-in.
2. You sign in as usual in your browser.
3. Moodle shows a page with a **Click here to launch the app** link that points
   to `moodlemobile://token=…`. Cancel any "open app" prompt, right-click the
   link, choose **Copy link address** and paste it into the hidden prompt.

MoodleBridge checks that the link was issued for this sign-in attempt and this
site (the link carries `md5(siteurl + passport)`), extracts the token and
discards the second, more powerful *private token* that Moodle also includes.

Use `--no-browser` on a remote machine to print the address instead of opening
a browser.

### Password

`moodlebridge login --method password --username you` exchanges your username
and password at `login/token.php` over HTTPS. The password is never stored.
This only works for accounts that log in with a Moodle password (not SSO).

### Existing token

Some sites let you create tokens under *Preferences → Security keys*.
`moodlebridge login --method token` stores such a token after verifying it.

## Where tokens are stored

Tokens are stored in the operating system's credential store via
[keyring](https://pypi.org/project/keyring/), under the service name
`moodlebridge` and the site's canonical URL:

| Platform | Store |
| --- | --- |
| Windows | Windows Credential Manager |
| macOS | Keychain |
| Linux | Secret Service (GNOME Keyring, KWallet) |

There is deliberately no plaintext fallback. On a headless machine without a
credential store, provide the token through an environment variable named
`MOODLEBRIDGE_TOKEN_<SITE>`, e.g. `MOODLEBRIDGE_TOKEN_UNI` for the site `uni`
(hyphens become underscores). The variable takes precedence over the keyring.

Logins are only possible from an interactive terminal. The MCP server cannot
log in, so an AI assistant never sees a password, a sign-in link or a token.

## Revoking access

`moodlebridge logout` deletes the token locally. To invalidate it on the server,
reset it under *Preferences → Security keys* in Moodle (if your site shows that
page) or log out of all sessions; site administrators can delete tokens under
*Site administration → Server → Web services → Manage tokens*.

## For site administrators

MoodleBridge needs nothing beyond what the official Moodle app needs:

- *Site administration → Mobile app → Mobile settings → Enable web services for
  mobile devices* (`enablemobilewebservice`).
- For browser sign-in, *Type of login* set to *Via a browser window* or
  *Via an embedded browser*, or OAuth 2 / SSO authentication enabled.
- The functions listed in [compatibility](compatibility.md) included in the
  *Moodle mobile web service* (they are by default).

MoodleBridge identifies itself with the user agent `MoodleBridge/<version>`.
It only calls read functions, makes requests only when a user runs a command
or an assistant calls a tool, and never polls in the background.
Administrators who do not want third-party tools to use the mobile service can
restrict it with the standard web-service capabilities.
