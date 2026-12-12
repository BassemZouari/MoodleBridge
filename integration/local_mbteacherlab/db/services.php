<?php
defined('MOODLE_INTERNAL') || die();

$functions = [
    'local_mbteacherlab_roster_band' => [
        'classname' => 'local_mbteacherlab\\external\\roster_band',
        'description' => 'Return a band for the single server-approved synthetic roster scope.',
        'type' => 'read',
        'ajax' => false,
        'capabilities' => 'local/mbteacherlab:readroster',
    ],
];
$services = [
    'MoodleBridge synthetic teacher lab' => [
        'functions' => ['local_mbteacherlab_roster_band'],
        'restrictedusers' => 1,
        'enabled' => 0,
        'shortname' => 'mbteacherlab',
        'downloadfiles' => 0,
        'uploadfiles' => 0,
    ],
];
