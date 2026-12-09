<?php
// Moodle configuration for the disposable integration-test site.
// The database credentials are synthetic and only reachable inside the
// lab's private Docker network.

unset($CFG);
global $CFG;
$CFG = new stdClass();

$CFG->dbtype = 'pgsql';
$CFG->dblibrary = 'native';
$CFG->dbhost = 'db';
$CFG->dbname = 'moodle';
$CFG->dbuser = 'moodle';
$CFG->dbpass = 'moodle-lab';
$CFG->prefix = 'mdl_';

$CFG->wwwroot = getenv('MOODLE_WWWROOT') ?: 'https://localhost:8443';
$CFG->sslproxy = true;   // TLS terminates at the Caddy proxy in front of Moodle.
$CFG->dataroot = '/var/www/moodledata';
$CFG->admin = 'admin';
$CFG->directorypermissions = 02777;
$CFG->noemailever = true;

require_once(__DIR__ . '/lib/setup.php');
