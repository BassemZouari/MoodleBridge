# Development

## Setup

MoodleBridge uses [uv](https://docs.astral.sh/uv/) for environments and the lock file.

```console
git clone https://github.com/bassemzouari/MoodleBridge
cd MoodleBridge
uv sync                      # creates .venv with runtime and dev dependencies
uv run moodlebridge --help
```

## Checks

```console
uv run ruff check .          # lint
uv run ruff format .         # format
uv run mypy                  # strict type checking
uv run pytest                # unit tests with coverage
```

CI runs all four on Linux, Windows and macOS with Python 3.12, 3.13 and 3.14.

Unit tests never touch the network, your keyring or your configuration:
`tests/conftest.py` sets a temporary configuration path, replaces the HTTP
transport with one that fails on any request, and installs a keyring backend
that always fails. `tests/fakemoodle.py` implements the Moodle web service
functions MoodleBridge uses, so the client, CLI and MCP server can be tested
end to end.

The package CI job also runs an independent calendar import check with
khal 0.14.1 through uvx. The check uses synthetic events and a disposable
local calendar, never a personal calendar or account. It verifies Unicode,
UTC dates and stable identifiers on repeated import; no runtime dependency
is added to MoodleBridge.

## Real-Moodle tests

`integration/lab.py` creates a disposable Moodle site in Docker:

- PostgreSQL
- Moodle on the official `moodlehq/moodle-php-apache` image
- a Caddy proxy that provides HTTPS with a private certificate authority

`integration/seed.php` fills the site with synthetic data, using Moodle's own
test-data generators:

- three courses
- a resource and a folder with known files
- assignments, one of them graded with feedback
- a quiz, a page and a URL activity
- an announcement, a forum discussion with a reply
- a notification

```console
git clone --depth 1 --branch v5.3.1 https://github.com/moodle/moodle.git ../moodle
uv run python integration/lab.py up ../moodle      # about 5 minutes; writes .integration/lab.json
MOODLEBRIDGE_IT_LAB=.integration/lab.json uv run pytest tests/integration
uv run python integration/lab.py down
```

The integration matrix also runs a CLI-only, synthetic teacher roster
aggregate probe after the student tests. It creates a separate fixture,
checks explicit account/course/activity/group scope and effective
capabilities, refuses unsupported assignment modes, and returns only a
coarse band of active-enrolment, submit-capable roster size. Counts under
ten are suppressed. This reduces exposure but is not formal anonymity
or differential privacy, and repeated observations could reveal changes.
The probe compares selected academic records before and after the reads.

This is a test of a proposed server-side contract, not an installed
external function, teacher client, permission grant, or production feature.
It does not qualify reading submissions or grades, or writing grades.
Do not run the probe against an institutional site. It is intentionally
run after existing integration tests because it seeds additional courses.

After the CLI roster probe, the matrix also installs a **test-only**
local plugin into the disposable site and exercises the real REST
service over the lab TLS proxy. The service defaults to disabled and
has a dedicated, explicitly granted capability and restricted users.
The zero-argument function uses one expiring server-owned scope, not
caller-chosen identifiers. The driver creates only synthetic short-lived
tokens, does not print them, and disables the fixture services and
removes their tokens after testing. The existing lab cleanup removes
the site. This is not a distributable production plugin or a grant of
institutional authorization. The selected academic tables are checked
around each request; authentication, logging and session records may change.

The site listens on `https://localhost:8443` only. The lab streams the
Moodle checkout into a Docker volume with `git archive`, so the checkout itself
is never modified. All images are pinned by digest.

The `integration` workflow runs this suite against Moodle 4.5 LTS and 5.3 on
every push, every pull request and once a week.

## Project layout

```text
src/moodlebridge/    the package (see architecture.md)
tests/               unit tests and the fake Moodle
tests/integration/   tests against a real Moodle site
integration/         Docker lab for those tests
docs/                user and developer documentation
```

## Releasing

1. Update `__version__` in `src/moodlebridge/__init__.py` and `CHANGELOG.md`.
2. Merge to `main` and wait for CI and the integration tests to pass.
3. Tag the release (`git tag -a v1.2.3 -m "MoodleBridge 1.2.3"`) and push the tag.
4. The `release` workflow:
   1. builds the sdist and wheel
   2. checks that the tag matches the package version
   3. runs the test suite and the built wheel on all three platforms
   4. creates build provenance attestations
   5. publishes a GitHub release with the artifacts

Verify an artifact with:

```console
gh attestation verify moodlebridge-1.2.3-py3-none-any.whl --repo bassemzouari/MoodleBridge
```
