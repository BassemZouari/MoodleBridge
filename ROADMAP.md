# Roadmap

MoodleBridge 1.x is a read-only tool for students. These are the directions
under consideration. Issues and discussion are welcome before any work starts.

## Next

- **Lesson content.** Investigate safe content-only retrieval without
  exposing assessment answers, bypassing restrictions or changing attempts.
- **Packaging.** Publish to PyPI with trusted publishing.

## Later

- **Teacher mode (opt-in).** Read submissions and grading status for courses
  you teach, and grade only after an explicit confirmation step. Write access
  needs a separate design, threat model and review. It will never be a flag
  on the read-only client.
- **Incremental sync for large courses.** Use `timemodified` to skip
  unchanged sections.

## Not planned

- Submitting work, posting to forums or taking quizzes on a user's behalf
  through an AI assistant.
- Scraping Moodle's HTML pages or using browser session cookies.
