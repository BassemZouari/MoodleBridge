<?php
namespace local_mbteacherlab\local;

defined('MOODLE_INTERNAL') || die();

/** Pure strict parser for one server-owned synthetic authorization record. */
final class scope {
    public static function parse(string $encoded, string $site, int $actor, int $now): array {
        if (strlen($encoded) > 1024 || $actor <= 0) {
            throw new \InvalidArgumentException('scope');
        }
        try {
            $data = json_decode($encoded, true, 4, JSON_THROW_ON_ERROR);
        } catch (\JsonException $e) {
            throw new \InvalidArgumentException('scope');
        }
        $keys = ['actor', 'course', 'expires_at', 'group', 'module', 'site'];
        if (!is_array($data)) {
            throw new \InvalidArgumentException('scope');
        }
        $actual = array_keys($data);
        sort($actual);
        if ($actual !== $keys || $data['site'] !== $site || $data['actor'] !== $actor) {
            throw new \InvalidArgumentException('scope');
        }
        foreach (['actor', 'course', 'module', 'group', 'expires_at'] as $key) {
            if (!is_int($data[$key]) || $data[$key] <= 0) {
                throw new \InvalidArgumentException('scope');
            }
        }
        if ($data['expires_at'] <= $now || $data['expires_at'] > $now + 3600) {
            throw new \InvalidArgumentException('scope');
        }
        unset($data['expires_at']);
        return $data;
    }
}
