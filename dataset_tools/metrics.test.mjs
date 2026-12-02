import { test } from 'node:test';
import assert from 'node:assert/strict';
import { baselineProfiles } from './metrics.mjs';

test('baseline profiles exclude future probe behavior and handle midnight', () => {
  const rows = [
    { session_id: 'a', account_persona_id: 'person', split: 'test', baseline: true,
      mean_bet: 10, started_at: '2026-01-01T23:00:00Z' },
    { session_id: 'b', account_persona_id: 'person', split: 'test', baseline: true,
      mean_bet: 20, started_at: '2026-01-03T01:00:00Z' },
    { session_id: 'c', account_persona_id: 'person', split: 'test', baseline: false,
      mean_bet: 1000, started_at: '2026-01-04T12:00:00Z' },
  ];
  const [profile] = baselineProfiles(rows);
  assert.deepEqual(profile.enrollment_sessions, ['a', 'b']);
  assert.equal(profile.mean_bet.mean, 15);
  assert.equal(profile.mean_bet.sd, 5);
  assert.ok(profile.mean_visit_hour_utc < 0.01 || profile.mean_visit_hour_utc > 23.99);
});
