# Security policy

## Supported versions

Security fixes are made for the latest release.

## Reporting a vulnerability

Please do not open a public issue for security problems. Report them
privately through GitHub's
[private vulnerability reporting](https://github.com/bassemzouari/MoodleBridge/security/advisories/new).

Please include:

- the MoodleBridge version (`moodlebridge --version`) and your operating system
- what an attacker could do and under which conditions
- steps to reproduce, or a proof of concept against a test site

Do not include real tokens, passwords or personal data from a Moodle site.

You can expect a first response within a week. After a fix is released, the
advisory is published with credit to the reporter, unless you prefer to stay
anonymous.

## Scope

In scope:

- token exposure
- connecting to or sending credentials to the wrong host
- bypassing the read-only allow-list
- file-system writes outside a sync or download destination
- anything that lets course content make MoodleBridge itself act against the user

Out of scope:

- vulnerabilities in Moodle itself (report those to the
  [Moodle security team](https://moodle.org/security/))
- the behavior of AI models that receive MoodleBridge's output

See [docs/security.md](docs/security.md) for the security model.
