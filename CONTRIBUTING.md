# Contributing to MoodleBridge

Thank you for considering a contribution.

## Ways to help

- **Compatibility reports.** Does MoodleBridge work with your institution's
  Moodle? Open an issue with the Moodle version and the feature list from
  `moodlebridge doctor`. Leave out your username and the site address if
  you prefer.
- **Bug reports.** Include the command, the full error message and the
  versions involved. Never include tokens, passwords, sign-in links or other
  people's data.
- **Pull requests.** For anything larger than a small fix, please open an issue
  first so we can agree on the approach.

## Development

See [docs/development.md](docs/development.md) for setup and the test suites.
Before opening a pull request, run:

```console
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

## Guidelines

- MoodleBridge is read-only. Pull requests that add write access to Moodle will
  not be merged until the design for that is in place (see [ROADMAP.md](ROADMAP.md)).
- New Moodle functions need:
  - an entry in the allow-list
  - a fake implementation in `tests/fakemoodle.py`
  - unit tests
  - where possible, a check in `tests/integration/`
- Treat all data from Moodle as untrusted. Parse it defensively and never put
  it in a URL, path or shell command without validation.
- Keep dependencies minimal. Discuss new runtime dependencies in an issue first.
- Keep user-facing messages short and actionable, and never include secrets in them.

By contributing, you agree that your contributions are licensed under the
[MIT License](LICENSE).

This project follows a [code of conduct](CODE_OF_CONDUCT.md).
