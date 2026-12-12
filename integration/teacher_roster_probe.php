<?php
// Synthetic integration lab only. Not a web service or installable plugin.
define('CLI_SCRIPT', true);
if (PHP_SAPI !== 'cli' || ($argv[1] ?? '') !== '--synthetic-lab' || count($argv) !== 2) {
    exit(2);
}
require('/var/www/html/config.php');
require_once($CFG->libdir . '/testing/generator/lib.php');
require_once($CFG->dirroot . '/group/lib.php');

if ($CFG->wwwroot !== 'https://localhost:8443' || $CFG->dbhost !== 'db'
        || $CFG->dataroot !== '/var/www/moodledata'
        || get_site()->shortname !== 'lab' || get_site()->fullname !== 'MoodleBridge Lab'
        || !$CFG->noemailever) {
    throw new RuntimeException('Not the disposable integration site.');
}

require_once('/tmp/mbteacherlab-roster-contract.php');

function mb_expect_denied(array $approved, array $requested, int &$calls): void {
    $before = $calls;
    try {
        mb_roster_band($approved, $requested, $calls);
    } catch (mb_scope_denied $e) {
        mb_assert($calls === $before, 'Denied request reached aggregate.');
        return;
    }
    throw new RuntimeException('Expected scope denial.');
}

// Only fixture setup mutates the disposable site. No service is registered.
\core\session\manager::set_user(get_admin());
$gen = new testing_data_generator();
$course = $gen->create_course(['shortname' => 'MB-TEACHER-PROBE', 'groupmode' => SEPARATEGROUPS,
    'groupmodeforce' => 0]);
$other = $gen->create_course(['shortname' => 'MB-TEACHER-OTHER']);
$othergroup = $gen->create_group(['courseid' => $other->id, 'name' => 'Foreign']);
$teacher = $gen->create_user(['username' => 'mbprobe_teacher']);
$outsider = $gen->create_user(['username' => 'mbprobe_outsider']);
$student = $gen->create_user(['username' => 'mbprobe_student']);
$gen->enrol_user($teacher->id, $course->id, 'teacher');
$gen->enrol_user($outsider->id, $other->id, 'teacher');
$gen->enrol_user($student->id, $course->id, 'student');
$groups = [];
foreach (['A' => 10, 'B' => 20, 'Small' => 9] as $name => $count) {
    $group = $gen->create_group(['courseid' => $course->id, 'name' => $name]);
    $groups[$name] = $group;
    for ($i = 0; $i < $count; $i++) {
        $user = $gen->create_user();
        $gen->enrol_user($user->id, $course->id, 'student');
        groups_add_member($group->id, $user->id);
    }
}
// Nine active enrolments and one suspended enrolment must remain suppressed.
$manual = $DB->get_record('enrol', ['courseid' => $course->id, 'enrol' => 'manual'], '*', MUST_EXIST);
$manualplugin = enrol_get_plugin('manual');
$suspended = $gen->create_user();
$gen->enrol_user($suspended->id, $course->id, 'student');
groups_add_member($groups['Small']->id, $suspended->id);
$manualplugin->update_user_enrol($manual, $suspended->id, ENROL_USER_SUSPENDED);
groups_add_member($groups['A']->id, $teacher->id);
groups_add_member($groups['Small']->id, $teacher->id);
$modules = [];
foreach ([
    'normal' => [],
    'blind' => ['blindmarking' => 1],
    'team' => ['teamsubmission' => 1],
    'workflow' => ['markingworkflow' => 1],
    'ungrouped' => ['groupmode' => NOGROUPS],
    'hidden' => ['visible' => 0],
] as $name => $overrides) {
    $assignment = $gen->create_module('assign', $overrides + [
        'course' => $course->id, 'name' => $name, 'groupmode' => SEPARATEGROUPS,
        'blindmarking' => 0, 'teamsubmission' => 0, 'markingworkflow' => 0,
    ]);
    $modules[$name] = (int)get_coursemodule_from_instance('assign', $assignment->id)->id;
}
$scope = [
    'site' => $CFG->wwwroot, 'actor' => (int)$teacher->id,
    'course' => (int)$course->id, 'module' => $modules['normal'],
    'group' => (int)$groups['A']->id,
];

foreach ([0 => null, 9 => null, 10 => '10-19', 19 => '10-19', 20 => '20-29',
        99 => '90-99', 100 => '100+', 150 => '100+'] as $count => $band) {
    mb_assert(mb_count_band($count) === [
        'status' => $band === null ? 'suppressed' : 'available', 'roster_band' => $band,
    ], 'Incorrect count-band boundary.');
}
$before = mb_records_digest();
$calls = 0;
\core\session\manager::set_user($teacher);
mb_assert(mb_roster_band($scope, $scope, $calls) === [
    'status' => 'available', 'roster_band' => '10-19',
], 'Expected group A band.');
$small = array_replace($scope, ['group' => (int)$groups['Small']->id]);
mb_assert(mb_roster_band($small, $small, $calls) === [
    'status' => 'suppressed', 'roster_band' => null,
], 'Small group not suppressed.');
foreach ([
    'site' => 'https://other.invalid', 'actor' => (int)$outsider->id,
    'course' => (int)$other->id, 'module' => $modules['hidden'],
    'group' => (int)$groups['B']->id,
] as $key => $value) {
    mb_expect_denied($scope, array_replace($scope, [$key => $value]), $calls);
}
// Matching requests with invalid trusted fixture scopes exercise the actual
// site, actor, course-module and group-course checks rather than equality alone.
foreach ([
    'site' => 'https://other.invalid', 'actor' => (int)$outsider->id,
    'course' => (int)$other->id, 'group' => (int)$othergroup->id,
] as $key => $value) {
    $bad = array_replace($scope, [$key => $value]);
    mb_expect_denied($bad, $bad, $calls);
}
foreach (['blind', 'team', 'workflow', 'ungrouped', 'hidden'] as $name) {
    $unsupported = array_replace($scope, ['module' => $modules[$name]]);
    mb_expect_denied($unsupported, $unsupported, $calls);
}
$foreign = array_replace($scope, ['group' => (int)$groups['B']->id]);
mb_expect_denied($foreign, $foreign, $calls);
$zero = array_replace($scope, ['group' => 0]);
mb_expect_denied($zero, $zero, $calls);

\core\session\manager::set_user($student);
$studentScope = array_replace($scope, ['actor' => (int)$student->id]);
mb_expect_denied($studentScope, $studentScope, $calls);
\core\session\manager::set_user($outsider);
$outsiderScope = array_replace($scope, ['actor' => (int)$outsider->id]);
mb_expect_denied($outsiderScope, $outsiderScope, $calls);

\core\session\manager::set_user(get_admin());
$adminScope = array_replace($scope, ['actor' => (int)$USER->id]);
mb_expect_denied($adminScope, $adminScope, $calls);
groups_remove_member($groups['A']->id, $teacher->id);
\core\session\manager::set_user($teacher);
mb_expect_denied($scope, $scope, $calls);
\core\session\manager::set_user(get_admin());
$manualplugin->update_user_enrol($manual, $teacher->id, ENROL_USER_SUSPENDED);
\core\session\manager::set_user($teacher);
mb_expect_denied($small, $small, $calls);
\core\session\manager::set_user(get_admin());
mb_assert($calls === 2, 'Unexpected number of aggregate reads.');
mb_assert(hash_equals($before, mb_records_digest()), 'Selected academic records changed.');
echo json_encode([
    'scope' => 'synthetic CLI-only server contract probe',
    'authorized_aggregate_calls' => $calls,
    'small_group_and_suspended_enrolment_suppression' => true,
    'count_band_boundaries' => true,
    'scope_mode_role_membership_denials' => true,
    'selected_academic_records_unchanged' => true,
], JSON_THROW_ON_ERROR) . PHP_EOL;
