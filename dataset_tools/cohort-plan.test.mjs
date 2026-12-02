import { test } from 'node:test';
import assert from 'node:assert/strict';
import { cohortPlan } from './record-browser.mjs';
import { buildPersonas } from './personas.mjs';

test('100-session cohort covers both ages, controls, and both kinds of handoff', () => {
  const personas = buildPersonas(392), plan = cohortPlan(personas, 392);
  assert.equal(plan.size, 100);
  for (const [kind, count] of [['none', 50], ['same_age_group', 25], ['cross_age_group', 25]]) {
    assert.equal([...plan.values()].filter((value) => value === kind).length, count);
  }
  assert.deepEqual(plan, cohortPlan(personas.map((p) => ({ ...p, visit_gap_hours: 1000, preferred_hour: 0 })), 392));
});
