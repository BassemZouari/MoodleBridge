<?php
defined('MOODLE_INTERNAL') || die();
function mb_assert(bool $condition, string $message): void {
    if (!$condition) {
        throw new RuntimeException($message);
    }
}

final class mb_scope_denied extends RuntimeException {}

/** Trusted fixture configuration, never a caller-provided authorization. */
function mb_roster_band(array $approved, array $requested, int &$aggregatecalls): array {
    global $CFG, $DB, $USER;
    if ($approved !== $requested || $approved['site'] !== $CFG->wwwroot
            || $approved['actor'] !== (int)$USER->id || is_siteadmin()
            || $approved['course'] <= 0 || $approved['module'] <= 0 || $approved['group'] <= 0) {
        throw new mb_scope_denied('scope');
    }
    $course = $DB->get_record('course', ['id' => $approved['course']]);
    $cm = get_coursemodule_from_id('assign', $approved['module']);
    if (!$course || !$course->visible || !$cm || (int)$cm->course !== $approved['course'] || !$cm->visible) {
        throw new mb_scope_denied('activity');
    }
    $context = context_module::instance($cm->id);
    if (!is_enrolled($context, $USER, '', true)
            || !has_capability('mod/assign:view', $context)
            || !has_any_capability(['mod/assign:viewgrades', 'mod/assign:grade'], $context)
            || !get_fast_modinfo($course, $USER->id)->get_cm($cm->id)->uservisible) {
        throw new mb_scope_denied('capability');
    }
    $instance = $DB->get_record('assign', ['id' => $cm->instance, 'course' => $course->id]);
    if (!$instance || !isset($instance->blindmarking, $instance->teamsubmission, $instance->markingworkflow)
            || (int)$instance->blindmarking !== 0 || (int)$instance->teamsubmission !== 0
            || (int)$instance->markingworkflow !== 0
            || (isset($instance->markinganonymous) && (int)$instance->markinganonymous !== 0)
            || (int)groups_get_activity_groupmode($cm, $course) !== SEPARATEGROUPS) {
        throw new mb_scope_denied('mode');
    }
    $group = groups_get_group($approved['group'], 'id,courseid');
    $allowed = groups_get_activity_allowed_groups($cm, $USER->id);
    if (!$group || (int)$group->courseid !== $approved['course']
            || !isset($allowed[$approved['group']])
            || !groups_is_member($approved['group'], $USER->id)
            || !groups_group_visible($approved['group'], $course, $cm, $USER->id)) {
        throw new mb_scope_denied('group');
    }
    // A server-side count, not a bulk participant or submission read.
    $aggregatecalls++;
    $count = count_enrolled_users($context, 'mod/assign:submit', $approved['group'], true);
    return mb_count_band($count);
}

function mb_count_band(int $count): array {
    mb_assert($count >= 0, 'Invalid aggregate count.');
    if ($count < 10) {
        return ['status' => 'suppressed', 'roster_band' => null];
    }
    if ($count >= 100) {
        return ['status' => 'available', 'roster_band' => '100+'];
    }
    $lower = intdiv($count, 10) * 10;
    return ['status' => 'available', 'roster_band' => $lower . '-' . ($lower + 9)];
}

// Selected academic records only; no record data or digests leave the lab.
function mb_records_digest(): string {
    global $DB;
    $tables = ['assign_grades', 'assign_submission', 'assign_user_flags', 'grade_grades',
        'assignfeedback_comments', 'assignsubmission_onlinetext', 'course_modules_completion',
        'lesson_attempts', 'quiz_attempts'];
    $digest = hash_init('sha256');
    foreach ($tables as $table) {
        hash_update($digest, $table . serialize($DB->get_records($table, [], 'id ASC')));
    }
    return hash_final($digest);
}
