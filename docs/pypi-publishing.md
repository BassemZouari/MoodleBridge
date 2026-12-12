# PyPI publishing

GitHub Releases remain the primary distribution channel. The separate
**Publish to PyPI** workflow is manually dispatched from main with an
existing stable tag. Its `publish` input defaults to false. Verification
does not request an OIDC token, grant access, or upload to PyPI.

The verification job checks the tag and tracked source, exact wheel and
source archive names, SHA-256 digests, package metadata and GitHub signed
build provenance. It does not rebuild distributions or execute their
contents. The publish job receives the exact verified bytes, checks their
digests again, and uses the pinned official PyPA publishing action. It
runs only with the explicit publish input and the `pypi` environment.

## Owner setup (before any publish dispatch)

1. Configure a GitHub Actions environment named `pypi`, restrict it to the
   main branch, and configure appropriate deployment approvals.
2. On PyPI, sign in and configure a pending Trusted Publisher (or add a
   publisher to the existing project if you own it):
   - Project: `moodlebridge`
   - Owner: `BassemZouari`
   - Repository: `MoodleBridge`
   - Workflow: `publish-pypi.yml`
   - Environment: `pypi`
3. Run verification-only from main and inspect the successful run before
   approving an explicit upload. A pending publisher does not reserve a
   project name. Do not proceed if ownership or scope is unclear.

See [PyPI Trusted Publishing](https://docs.pypi.org/trusted-publishers/).
No long-lived API token is needed. A public PyPI version lookup that returns
404 does not establish ownership or name availability.

If an upload fails, inspect the public version metadata and file hashes
before any recovery. PyPI may accept only part of a distribution set.
An ordinary publish dispatch refuses a partial version. After inspecting
the failure, explicitly set both `publish` and `recover_partial` to true
to upload only missing files. Every existing file must have an expected
filename, an exact matching SHA-256 digest and not be yanked; any mismatch
or unexpected file stops the operation. A complete matching version is a
no-op. A missing version cannot be recovered. No automatic retries,
overwrites or deletions are performed. Verify both published hashes and a
clean install after an authorized upload. The
verification-only workflow is safe to run again for the same stable tag.
