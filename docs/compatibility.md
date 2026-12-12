# Moodle compatibility

## Tested versions

Every change is tested in CI against freshly installed sites:

| Moodle | PHP | Database | Status |
| --- | --- | --- | --- |
| 4.5 LTS (4.5.16) | 8.3 | PostgreSQL 17 | tested |
| 5.3 (5.3.1) | 8.3 | PostgreSQL 17 | tested |

The integration suite covers browser and password sign-in, every client
method, file downloads, course sync, the CLI and the MCP server
(see [development](development.md#real-moodle-tests)).

Older 4.x releases offer the same web service functions and are expected to
work, but are not tested. Compatibility reports from other sites are welcome:
open an issue with the output of `moodlebridge doctor` (it contains no
personal data apart from your username, which you may remove).

## Required site configuration

- HTTPS.
- *Enable web services for mobile devices* (on at most universities, because
  the official Moodle app needs it).
- For browser sign-in: *Type of login* set to a browser option, or OAuth 2 / SSO.
  See [authentication](authentication.md#for-site-administrators).

## Web service functions

MoodleBridge calls only these functions of the *Moodle mobile web service*.
`moodlebridge doctor` shows which features your site offers; a missing function
disables only the features that depend on it.

| Feature | Functions |
| --- | --- |
| identity check (always) | `core_webservice_get_site_info` |
| courses | `core_enrol_get_users_courses` |
| course contents and files | `core_course_get_contents` |
| advisory course updates | `core_course_get_updates_since` |
| course search | `core_course_search_courses` |
| deadlines | `core_calendar_get_action_events_by_timesort`, falling back to assignment and quiz dates |
| assignments | `mod_assign_get_assignments`, `mod_assign_get_submission_status` |
| quizzes | `mod_quiz_get_quizzes_by_courses` |
| grades | `gradereport_user_get_grade_items`, `gradereport_overview_get_course_grades` |
| forums and announcements | `mod_forum_get_forums_by_courses`, `mod_forum_get_forum_discussions`, `mod_forum_get_discussion_posts` |
| pages | `mod_page_get_pages_by_courses` |
| books and chapter text | `core_course_get_contents` and the existing authenticated file endpoint |
| glossaries | `mod_glossary_get_glossaries_by_courses`, `mod_glossary_get_entries_by_letter` |
| lessons and access status | `mod_lesson_get_lessons_by_courses`, `mod_lesson_get_lesson_access_information` |
| notifications | `message_popup_get_popup_notifications` |

Files are downloaded from `webservice/pluginfile.php`, the token-authenticated
file endpoint used by the Moodle app.

The allow-list is enforced in code: any other function name is rejected before
a request is made.

Book reading uses Moodle's exported chapter structure and HTML files, not
browser scraping. It requires the mobile service to export the book contents.
If the structure is absent or invalid, the command reports an error rather
than inventing chapter links or bypassing access controls.

## Known differences between sites

- Sites can remove functions from the mobile service or restrict capabilities.
  MoodleBridge reports `function_unavailable` or `access_denied` for the
  affected feature and keeps working otherwise.
- Course search finds only courses visible in the site's course catalogue.
- Grades and feedback appear only once the teacher has released them.
- Timeline deadlines follow Moodle's dashboard rules: an activity appears only
  when Moodle considers an action due (for example an unsubmitted assignment).
