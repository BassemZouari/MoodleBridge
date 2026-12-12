<?php
namespace local_mbteacherlab\external;

use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_single_structure;
use core_external\external_value;
use local_mbteacherlab\local\scope;

defined('MOODLE_INTERNAL') || die();

/** Lab-only adapter. No caller-selected user, activity, group, or query. */
final class roster_band extends external_api {
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([]);
    }

    public static function execute(): array {
        global $CFG, $USER;
        self::validate_parameters(self::execute_parameters(), []);
        if (!defined('WS_SERVER') || !WS_SERVER
                || $CFG->wwwroot !== 'https://localhost:8443' || $CFG->dbhost !== 'db'
                || $CFG->dataroot !== '/var/www/moodledata' || !$CFG->noemailever
                || !in_array($CFG->dirroot, ['/var/www/html', '/var/www/html/public'], true)
                || get_site()->shortname !== 'lab' || get_site()->fullname !== 'MoodleBridge Lab'
                || !isloggedin() || isguestuser() || is_siteadmin()) {
            throw new \moodle_exception('scopedenied', 'local_mbteacherlab');
        }
        $encoded = get_config('local_mbteacherlab', 'scope');
        if (!is_string($encoded)) {
            throw new \moodle_exception('scopedenied', 'local_mbteacherlab');
        }
        try {
            $approved = scope::parse($encoded, $CFG->wwwroot, (int)$USER->id, time());
        } catch (\InvalidArgumentException $e) {
            throw new \moodle_exception('scopedenied', 'local_mbteacherlab');
        }
        $cm = get_coursemodule_from_id('assign', $approved['module']);
        if (!$cm || (int)$cm->course !== $approved['course']) {
            throw new \moodle_exception('scopedenied', 'local_mbteacherlab');
        }
        $context = \context_module::instance($cm->id);
        self::validate_context($context);
        require_capability('local/mbteacherlab:readroster', $context);
        require_once($CFG->dirroot . '/group/lib.php');
        require_once(__DIR__ . '/../../locallib.php');
        $calls = 0;
        try {
            return \mb_roster_band($approved, $approved, $calls);
        } catch (\mb_scope_denied $e) {
            throw new \moodle_exception('scopedenied', 'local_mbteacherlab');
        }
    }

    public static function execute_returns(): external_single_structure {
        return new external_single_structure([
            'status' => new external_value(PARAM_TEXT, 'available or suppressed'),
            'roster_band' => new external_value(PARAM_TEXT, 'Coarse roster band or null',
                VALUE_REQUIRED, null, NULL_ALLOWED),
        ]);
    }
}
