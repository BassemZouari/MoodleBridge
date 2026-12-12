<?php
defined('MOODLE_INTERNAL') || die();
$capabilities = [
    'local/mbteacherlab:readroster' => [
        'riskbitmask' => RISK_PERSONAL,
        'captype' => 'read',
        'contextlevel' => CONTEXT_MODULE,
        'archetypes' => [],
    ],
];
