# Roadmap

MoodleBridge 1.x is a read-only tool for students. These are the directions
under consideration. Issues and discussion are welcome before any work starts.

## Next

- **Knowledge retrieval.** Explicit local selected-source indexing is the first step;
  investigate safe lifecycle management and optional authorized assistant access.

- **Lesson content.** Investigate safe content-only retrieval without
  exposing assessment answers, bypassing restrictions or changing attempts.
- **Packaging.** Qualify the separate [PyPI trusted publishing workflow](docs/pypi-publishing.md) and owner setup.

## Later

- **Teacher mode (opt-in).** Read submissions and grading status for courses
  you teach, and grade only after an explicit confirmation step. Write access
  needs a separate design, threat model and review. It will never be a flag
  on the read-only client.
- **Incremental sync for large courses.** Investigate a reliable per-file
  change contract. Aggregate timestamps and module update hints do not prove
  an unchanged inventory or current access. Full metadata remains required
  for safe synchronization until a stronger contract is qualified.

## Not planned

- Submitting work, posting to forums or taking quizzes on a user's behalf
  through an AI assistant.
- Scraping Moodle's HTML pages or using browser session cookies.
