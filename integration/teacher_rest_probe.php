<?php
// Synthetic-only CLI driver. Credentials stay in this process and POST bodies.
define('CLI_SCRIPT', true);
if (PHP_SAPI !== 'cli' || count($argv) !== 2
        || !in_array($argv[1], ['--check-site', '--synthetic-lab'], true)) {
    exit(2);
}
require('/var/www/html/config.php');
require_once($CFG->dirroot . '/group/lib.php');
require_once($CFG->dirroot . '/webservice/lib.php');

// Do not dump exceptions, request bodies, or stack arguments: tokens exist
// only in this synthetic process and the HTTPS request. Stage labels are fixed.
$mbstage = 'site guard';
set_exception_handler(static function (Throwable $e): void {
    global $mbstage;
    $code = $e instanceof moodle_exception ? (string)$e->errorcode : '';
    if (!preg_match('/^[a-zA-Z0-9_]{0,80}$/D', $code)) {
        $code = '';
    }
    fwrite(STDERR, 'REST fixture failure: ' . $mbstage . '; ' . get_class($e)
        . '; code=' . $code . '; at ' . basename($e->getFile()) . ':' . $e->getLine() . PHP_EOL);
    foreach (array_slice($e->getTrace(), 0, 3) as $frame) {
        if (isset($frame['file'], $frame['line'])) {
            fwrite(STDERR, '  at ' . basename($frame['file']) . ':' . (int)$frame['line'] . PHP_EOL);
        }
    }
    exit(1);
});

if ($CFG->wwwroot !== 'https://localhost:8443' || $CFG->dbhost !== 'db'
        || $CFG->dataroot !== '/var/www/moodledata'
        || get_site()->shortname !== 'lab' || get_site()->fullname !== 'MoodleBridge Lab'
        || !$CFG->noemailever || !in_array($CFG->dirroot, ['/var/www/html', '/var/www/html/public'], true)) {
    throw new RuntimeException('Not the disposable integration site.');
}
$teacher = $DB->get_record('user', ['username' => 'mbprobe_teacher'], '*', MUST_EXIST);
$course = $DB->get_record('course', ['shortname' => 'MB-TEACHER-PROBE'], '*', MUST_EXIST);
$other = $DB->get_record('course', ['shortname' => 'MB-TEACHER-OTHER'], '*', MUST_EXIST);
if ($argv[1] === '--check-site') {
    if (is_dir($CFG->dirroot . '/local/mbteacherlab')) {
        throw new RuntimeException('Lab service already installed.');
    }
    echo $CFG->dirroot . PHP_EOL;
    exit(0);
}
require_once($CFG->dirroot . '/local/mbteacherlab/locallib.php');
\core\session\manager::set_user(get_admin());

$mbstage = 'service defaults';
$function = 'local_mbteacherlab_roster_band';
$capability = 'local/mbteacherlab:readroster';
$service = $DB->get_record('external_services', ['shortname' => 'mbteacherlab'], '*', MUST_EXIST);
mb_assert((int)$service->enabled === 0 && (int)$service->restrictedusers === 1
    && (int)$service->downloadfiles === 0 && (int)$service->uploadfiles === 0,
    'Service defaults changed.');
$links = $DB->get_records('external_services_functions', ['functionname' => $function]);
mb_assert(count($links) === 1 && (int)reset($links)->externalserviceid === (int)$service->id
    && $DB->count_records('external_services_functions', ['externalserviceid' => $service->id]) === 1,
    'Function must belong only to its dedicated service.');
mb_assert(!$DB->record_exists('external_services_users', ['externalserviceid' => $service->id]),
    'Unexpected service members.');
mb_assert(!get_config('local_mbteacherlab', 'scope'), 'Unexpected default scope.');
$mbstage = 'restore synthetic roster';
$group = $DB->get_record('groups', ['courseid' => $course->id, 'name' => 'A'], '*', MUST_EXIST);
$small = $DB->get_record('groups', ['courseid' => $course->id, 'name' => 'Small'], '*', MUST_EXIST);
$foreign = $DB->get_record('groups', ['courseid' => $course->id, 'name' => 'B'], '*', MUST_EXIST);
$outsider = $DB->get_record('user', ['username' => 'mbprobe_outsider'], '*', MUST_EXIST);
$manual = $DB->get_record('enrol', ['courseid' => $course->id, 'enrol' => 'manual'], '*', MUST_EXIST);
$manualplugin = enrol_get_plugin('manual');
$manualplugin->update_user_enrol($manual, $teacher->id, ENROL_USER_ACTIVE);
groups_add_member($group->id, $teacher->id);
$role = $DB->get_record('role', ['shortname' => 'teacher'], '*', MUST_EXIST);
$mbstage = 'module capability setup';
$modules = [];
foreach (['normal', 'hidden', 'blind', 'team', 'workflow', 'ungrouped'] as $name) {
    $assign = $DB->get_record('assign', ['course' => $course->id, 'name' => $name], '*', MUST_EXIST);
    $cm = get_coursemodule_from_instance('assign', $assign->id, $course->id, false, MUST_EXIST);
    $modules[$name] = (int)$cm->id;
    $ctx = context_module::instance($cm->id);
    mb_assert(!has_capability($capability, $ctx, $teacher->id), 'Implicit teacher grant.');
    assign_capability($capability, CAP_ALLOW, $role->id, $ctx->id, true);
}
$context = context_module::instance($modules['normal']);
$approved = [
    'site' => $CFG->wwwroot, 'actor' => (int)$teacher->id, 'course' => (int)$course->id,
    'module' => $modules['normal'], 'group' => (int)$group->id, 'expires_at' => time() + 1800,
];

function mb_set_scope(array $scope): void {
    set_config('scope', json_encode($scope, JSON_THROW_ON_ERROR), 'local_mbteacherlab');
}
function mb_test_token(stdClass $service, int $actor, context $context, int $expiry): string {
    return \core_external\util::generate_token(EXTERNAL_TOKEN_PERMANENT, $service, $actor, $context, $expiry);
}

// Connect only to the fixture's TLS proxy, with the freshly created lab CA.
// No redirects, external URL input, token logging, or response body in errors.
$mbstage = 'TLS configuration';
$proxyip = gethostbyname('proxy');
mb_assert(filter_var($proxyip, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) !== false, 'Lab proxy unavailable.');
$ca = '/tmp/mbteacherlab-ca.pem';
mb_assert(is_readable($ca), 'Lab CA missing.');
function mb_rest(string $token, string $function, array $params = []): array {
    global $proxyip, $ca;
    $body = '';
    $ch = curl_init('https://localhost:8443/webservice/rest/server.php');
    curl_setopt_array($ch, [
        CURLOPT_POST => true,
        CURLOPT_POSTFIELDS => http_build_query([
            'wstoken' => $token, 'wsfunction' => $function, 'moodlewsrestformat' => 'json',
        ] + $params),
        CURLOPT_RESOLVE => ['localhost:8443:' . $proxyip],
        CURLOPT_CAINFO => $ca, CURLOPT_SSL_VERIFYPEER => true, CURLOPT_SSL_VERIFYHOST => 2,
        CURLOPT_PROXY => '', CURLOPT_FOLLOWLOCATION => false,
        CURLOPT_CONNECTTIMEOUT => 10, CURLOPT_TIMEOUT => 30,
        CURLOPT_WRITEFUNCTION => static function ($ch, string $chunk) use (&$body): int {
            if (strlen($body) + strlen($chunk) > 65536) {
                return 0;
            }
            $body .= $chunk;
            return strlen($chunk);
        },
    ]);
    try {
        $ok = curl_exec($ch);
        $status = curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
        if ($ok !== true || $status !== 200) {
            fwrite(STDERR, 'REST transport status=' . (int)$status . '; curl_errno=' . curl_errno($ch) . PHP_EOL);
            throw new RuntimeException('REST transport failed.');
        }
    } finally {
        curl_close($ch);
    }
    $decoded = json_decode($body, true, 16, JSON_THROW_ON_ERROR);
    mb_assert(is_array($decoded), 'Invalid REST response.');
    return $decoded;
}
$passed = 0;
function mb_check_rest(string $label, string $token, ?array $expected, array $params = [],
        string $function = 'local_mbteacherlab_roster_band'): void {
    global $passed, $mbstage;
    $mbstage = 'REST case ' . $label;
    $before = mb_records_digest();
    $result = mb_rest($token, $function, $params);
    if ($expected === null) {
        mb_assert(isset($result['exception'], $result['errorcode'])
            && !array_key_exists('status', $result) && !array_key_exists('roster_band', $result),
            'Expected Moodle denial: ' . $label);
    } else {
        if ($result !== $expected) {
            $code = $result['errorcode'] ?? '';
            if (is_string($code) && preg_match('/^[a-zA-Z0-9_]{1,80}$/D', $code)) {
                fwrite(STDERR, 'REST error code=' . $code . PHP_EOL);
            }
            throw new RuntimeException('Unexpected aggregate response.');
        }
    }
    mb_assert(hash_equals($before, mb_records_digest()), 'Selected academic records changed: ' . $label);
    $passed++;
    fwrite(STDERR, 'PASS ' . $label . PHP_EOL);
}
$band = ['status' => 'available', 'roster_band' => '10-19'];
$suppressed = ['status' => 'suppressed', 'roster_band' => null];
$cleanup = [$service->id];
try {
    $mbstage = 'synthetic token setup';
    $system = context_system::instance();
    $token = mb_test_token($service, $teacher->id, $system, time() + 1800);
    $wrongactor = mb_test_token($service, $outsider->id, $system, time() + 1800);
    $expired = mb_test_token($service, $teacher->id, $system, time() - 60);
    $wrongcontext = mb_test_token($service, $teacher->id, context_module::instance($modules['ungrouped']), time() + 1800);
    $mbstage = 'unrelated service and membership setup';
    $ws = new webservice();
    $secondid = $ws->add_external_service((object)[
        'name' => 'MoodleBridge synthetic unrelated service', 'shortname' => 'mbteacherlab_unrelated',
        'enabled' => 1, 'restrictedusers' => 1, 'downloadfiles' => 0, 'uploadfiles' => 0,
    ]);
    $cleanup[] = $secondid;
    $second = $DB->get_record('external_services', ['id' => $secondid], '*', MUST_EXIST);
    $ws->add_external_function_to_service('core_webservice_get_site_info', $secondid);
    $member = (object)['externalserviceid' => $service->id, 'userid' => $teacher->id];
    $ws->add_ws_authorised_user($member);
    $ws->add_ws_authorised_user((object)['externalserviceid' => $service->id, 'userid' => $outsider->id]);
    $ws->add_ws_authorised_user((object)['externalserviceid' => $secondid, 'userid' => $teacher->id]);
    $wrongservice = mb_test_token($second, $teacher->id, $system, time() + 1800);
    mb_set_scope($approved);
    mb_check_rest('disabled service', $token, null);
    $DB->set_field('external_services', 'enabled', 1, ['id' => $service->id]);
    mb_check_rest('approved roster', $token, $band);
    mb_check_rest('wrong service', $wrongservice, null);
    mb_check_rest('other actor', $wrongactor, null);
    mb_check_rest('expired token', $expired, null);
    mb_check_rest('wrong context', $wrongcontext, null);
    mb_check_rest('unexpected selector', $token, null, ['groupid' => $foreign->id]);
    mb_check_rest('not a general purpose token', $token, null, [], 'core_webservice_get_site_info');
    $ws->remove_ws_authorised_user($teacher, $service->id);
    mb_check_rest('removed service membership', $token, null);
    $ws->add_ws_authorised_user($member);
    mb_check_rest('restored service membership', $token, $band);
    unassign_capability($capability, $role->id, $context->id);
    mb_check_rest('removed explicit capability', $token, null);
    assign_capability($capability, CAP_ALLOW, $role->id, $context->id, true);
    mb_set_scope(array_replace($approved, ['expires_at' => time() - 1]));
    mb_check_rest('expired scope', $token, null);
    unset_config('scope', 'local_mbteacherlab');
    mb_check_rest('missing scope', $token, null);
    set_config('scope', '{invalid', 'local_mbteacherlab');
    mb_check_rest('malformed scope', $token, null);
    mb_set_scope(array_replace($approved, ['group' => (int)$foreign->id]));
    mb_check_rest('unassigned group', $token, null);
    mb_set_scope(array_replace($approved, ['group' => (int)$small->id]));
    mb_check_rest('small roster', $token, $suppressed);
    foreach (['hidden', 'blind', 'team', 'workflow', 'ungrouped'] as $name) {
        mb_set_scope(array_replace($approved, ['module' => $modules[$name]]));
        mb_check_rest('unsupported ' . $name, $token, null);
    }
    mb_set_scope($approved);
    groups_remove_member($group->id, $teacher->id);
    mb_check_rest('removed group membership', $token, null);
    groups_add_member($group->id, $teacher->id);
    $manualplugin->update_user_enrol($manual, $teacher->id, ENROL_USER_SUSPENDED);
    mb_check_rest('suspended enrolment', $token, null);
    $manualplugin->update_user_enrol($manual, $teacher->id, ENROL_USER_ACTIVE);
    mb_check_rest('restored scope', $token, $band);
} finally {
    // Deactivate synthetic services and remove only their disposable tokens.
    // Preserve the last stage for sanitized failure diagnostics.
    unset_config('scope', 'local_mbteacherlab');
    foreach ($cleanup as $id) {
        $DB->set_field('external_services', 'enabled', 0, ['id' => $id]);
        $DB->delete_records('external_tokens', ['externalserviceid' => $id]);
    }
}
mb_assert($passed === 24, 'Unexpected REST case count.');
echo json_encode(['synthetic_rest_cases' => $passed, 'selected_academic_records_unchanged' => true,
    'synthetic_services_disabled' => true], JSON_THROW_ON_ERROR) . PHP_EOL;
