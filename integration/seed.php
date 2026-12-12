<?php
// Seeds a disposable Moodle test site with synthetic data for MoodleBridge's
// integration tests and prints a JSON description of what was created.
// Never run this against a real Moodle site.

define('CLI_SCRIPT', true);

require('/var/www/html/config.php');
require_once($CFG->libdir . '/adminlib.php');
require_once($CFG->libdir . '/testing/generator/lib.php');
require_once($CFG->dirroot . '/mod/assign/locallib.php');
require_once($CFG->dirroot . '/mod/forum/lib.php');

\core\session\manager::set_user(get_admin());

// Web services for mobile devices, exactly as the admin setting enables them.
$setting = new admin_setting_enablemobileservice('enablemobilewebservice', '', '', 0);
$setting->write_setting(1);
set_config('enablewebservices', 1);
set_config('typeoflogin', 2, 'tool_mobile'); // Browser SSO, so launch.php can be exercised.

$now = time();
$gen = new testing_data_generator();
$password = getenv('LAB_STUDENT_PASSWORD') ?: 'Student-Pass-1';

$student = $gen->create_user(['username' => 'student1', 'password' => $password,
    'firstname' => 'Sam', 'lastname' => 'Student', 'email' => 'student1@example.invalid']);
$teacher = $gen->create_user(['username' => 'teacher1', 'password' => $password . 'T',
    'firstname' => 'Pat', 'lastname' => 'Professor', 'email' => 'teacher1@example.invalid']);

$alg = $gen->create_course(['fullname' => 'Algorithms and Data Structures', 'shortname' => 'ALG',
    'summary' => '<p>Sorting, searching and graphs.</p>', 'startdate' => $now - 30 * DAYSECS]);
$net = $gen->create_course(['fullname' => 'Computer Networks', 'shortname' => 'NET',
    'startdate' => $now - 30 * DAYSECS]);
$ml = $gen->create_course(['fullname' => 'Machine Learning Seminar', 'shortname' => 'ML',
    'summary' => '<p>Open for self enrolment.</p>']);
$self = enrol_get_plugin('self');
foreach ($DB->get_records('enrol', ['courseid' => $ml->id, 'enrol' => 'self']) as $instance) {
    $self->update_status($instance, ENROL_INSTANCE_ENABLED);
}

foreach ([$alg, $net] as $course) {
    $gen->enrol_user($student->id, $course->id, 'student');
    $gen->enrol_user($teacher->id, $course->id, 'editingteacher');
}

/** Creates a draft area with the given files and returns its item id. */
function draft_files(array $files): int {
    global $USER;
    $itemid = file_get_unused_draft_itemid();
    $fs = get_file_storage();
    foreach ($files as $path => $content) {
        $filepath = '/' . trim(dirname('/' . $path), '/');
        $filepath = $filepath === '/' ? '/' : $filepath . '/';
        $fs->create_file_from_string([
            'component' => 'user', 'filearea' => 'draft', 'itemid' => $itemid,
            'contextid' => context_user::instance($USER->id)->id,
            'filepath' => $filepath, 'filename' => basename($path),
        ], $content);
    }
    return $itemid;
}

$files = [
    'syllabus' => "MoodleBridge lab syllabus: merge sort, quicksort, heaps.\n",
    'slides' => "Week 1 slides: stable sorting algorithms.\n",
    'extra' => "Extra reading in a sub folder.\n",
];

$resource = $gen->create_module('resource', ['course' => $alg->id, 'name' => 'Syllabus',
    'files' => draft_files(['syllabus.txt' => $files['syllabus']])]);
$folder = $gen->create_module('folder', ['course' => $alg->id, 'name' => 'Week 1 slides', 'section' => 1,
    'files' => draft_files(['slides.txt' => $files['slides'], 'more/extra.txt' => $files['extra']])]);
$page = $gen->create_module('page', ['course' => $alg->id, 'name' => 'Reading list', 'section' => 1,
    'content' => '<h2>Books</h2><ul><li>CLRS</li><li>Sedgewick</li></ul>']);
$url = $gen->create_module('url', ['course' => $alg->id, 'name' => 'Sorting visualizer', 'section' => 1,
    'externalurl' => 'https://example.org/sorting']);

$due = $now + 3 * DAYSECS;
$assign = $gen->create_module('assign', ['course' => $alg->id, 'name' => 'Exercise 1', 'section' => 1,
    'intro' => '<p>Implement <b>merge sort</b>.</p>', 'allowsubmissionsfromdate' => $now - DAYSECS,
    'duedate' => $due, 'assignsubmission_onlinetext_enabled' => 1]);
$graded = $gen->create_module('assign', ['course' => $alg->id, 'name' => 'Exercise 0', 'section' => 1,
    'intro' => '<p>Warm-up.</p>', 'duedate' => $now - 2 * DAYSECS, 'grade' => 20,
    'assignfeedback_comments_enabled' => 1]);
$cm = get_coursemodule_from_instance('assign', $graded->id);
$gradedassign = new assign(context_module::instance($cm->id), $cm, $alg);
$gradedassign->save_grade($student->id, (object) [
    'grade' => 18, 'attemptnumber' => -1, 'addattempt' => 0, 'applytoall' => 0,
    'sendstudentnotifications' => 0,
    'assignfeedbackcomments_editor' => ['text' => '<p>Good work.</p>', 'format' => FORMAT_HTML],
]);

$quiz = $gen->create_module('quiz', ['course' => $net->id, 'name' => 'Quiz 1',
    'timeopen' => $now - DAYSECS, 'timeclose' => $now + 5 * DAYSECS, 'timelimit' => 1800, 'attempts' => 2]);

$book = $gen->create_module('book', ['course' => $net->id, 'name' => 'Networking handbook']);
$bookgen = $gen->get_plugin_generator('mod_book');
$chapter1 = $bookgen->create_chapter(['bookid' => $book->id, 'pagenum' => 1,
    'title' => 'Transport', 'content' => '<p>Reliable delivery.</p>', 'contentformat' => FORMAT_HTML]);
$chapter2 = $bookgen->create_chapter(['bookid' => $book->id, 'pagenum' => 2, 'subchapter' => 1,
    'title' => 'TCP', 'content' => '<p>Sequence numbers.</p>', 'contentformat' => FORMAT_HTML]);
$bookgen->create_chapter(['bookid' => $book->id, 'pagenum' => 3, 'hidden' => 1,
    'title' => 'Hidden test chapter', 'content' => '<p>Hidden synthetic text.</p>']);

$glossary = $gen->create_module('glossary', ['course' => $net->id, 'name' => 'Networking terms',
    'showall' => 1, 'showalphabet' => 1, 'showspecial' => 0, 'defaultapproval' => 0]);
$glossarygen = $gen->get_plugin_generator('mod_glossary');
$glossarygen->create_entry(['glossaryid' => $glossary->id, 'userid' => $teacher->id,
    'concept' => 'Packet', 'definition' => '<p>Unit of network data.</p>',
    'definitionformat' => FORMAT_HTML, 'approved' => 1]);
$glossarygen->create_entry(['glossaryid' => $glossary->id, 'userid' => $student->id,
    'concept' => 'Buffer', 'definition' => '<p>Temporary storage.</p>', 'approved' => 0]);
$glossarygen->create_entry(['glossaryid' => $glossary->id, 'userid' => $teacher->id,
    'concept' => 'Unapproved private term', 'definition' => 'Not approved.', 'approved' => 0]);

$lesson = $gen->create_module('lesson', ['course' => $net->id, 'name' => 'Networking lesson',
    'intro' => '<p>Transport overview.</p>', 'introformat' => FORMAT_HTML, 'practice' => 1,
    'timelimit' => 0, 'usepassword' => 0]);
$lockedlesson = $gen->create_module('lesson', ['course' => $net->id, 'name' => 'Locked lesson',
    'usepassword' => 1, 'password' => 'synthetic-lesson-password']);
$lessongen = $gen->get_plugin_generator('mod_lesson');
$lessongen->create_content($lesson, ['title' => 'Transport overview']);
$lessongen->create_content($lockedlesson, ['title' => 'Protected page']);

$forumgen = $gen->get_plugin_generator('mod_forum');
$news = forum_get_course_forum($alg->id, 'news');
$announcement = $forumgen->create_discussion(['course' => $alg->id, 'forum' => $news->id,
    'userid' => $teacher->id, 'name' => 'Room change',
    'message' => '<p>The lecture moves to <a href="https://example.org/room">room 1</a>.</p>']);
$qa = $gen->create_module('forum', ['course' => $alg->id, 'name' => 'Questions and answers', 'type' => 'general']);
$question = $forumgen->create_discussion(['course' => $alg->id, 'forum' => $qa->id,
    'userid' => $student->id, 'name' => 'Is merge sort stable?', 'message' => '<p>Is it?</p>']);
$forumgen->create_post(['discussion' => $question->id, 'parent' => $question->firstpost,
    'userid' => $teacher->id, 'subject' => 'Re: Is merge sort stable?', 'message' => '<p>Yes, it is.</p>']);

$message = new \core\message\message();
$message->courseid = $alg->id;
$message->component = 'mod_assign';
$message->name = 'assign_notification';
$message->notification = 1;
$message->userfrom = $teacher;
$message->userto = $student;
$message->subject = 'Feedback released';
$message->fullmessage = 'Your feedback for Exercise 0 is available.';
$message->fullmessageformat = FORMAT_PLAIN;
$message->fullmessagehtml = '<p>Your feedback for Exercise 0 is available.</p>';
$message->smallmessage = 'Feedback released';
$message->contexturl = (new moodle_url('/mod/assign/view.php', ['id' => $cm->id]))->out(false);
$notificationid = message_send($message);

echo json_encode([
    'wwwroot' => $CFG->wwwroot,
    'release' => $CFG->release,
    'username' => 'student1',
    'user_id' => (int) $student->id,
    'courses' => ['alg' => (int) $alg->id, 'net' => (int) $net->id, 'ml' => (int) $ml->id],
    'files' => [
        'syllabus.txt' => $files['syllabus'],
        'slides.txt' => $files['slides'],
        'extra.txt' => $files['extra'],
    ],
    'page_module' => (int) $page->cmid,
    'book_module' => (int) $book->cmid,
    'glossary' => (int) $glossary->id,
    'lesson' => (int) $lesson->id,
    'lockedlesson' => (int) $lockedlesson->id,
    'book_chapters' => [(int) $chapter1->id, (int) $chapter2->id],
    'assignment' => ['id' => (int) $assign->id, 'module' => (int) $assign->cmid, 'due' => $due],
    'graded_assignment' => (int) $graded->id,
    'quiz' => (int) $quiz->id,
    'news_forum' => (int) $news->id,
    'qa_forum' => (int) $qa->id,
    'announcement' => (int) $announcement->id,
    'discussion' => (int) $question->id,
    'notification' => (bool) $notificationid,
], JSON_PRETTY_PRINT) . "\n";
