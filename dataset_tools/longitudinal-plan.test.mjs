import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildPersonas } from './personas.mjs';
import { buildLongitudinalPlan } from './longitudinal-plan.mjs';

const personas = buildPersonas(393);

test('default plan has 100 users, 15 sessions each, stable traits and varying rounds', () => {
  const plan = buildLongitudinalPlan(personas);
  assert.equal(plan.personas.length, 100);
  assert.equal(plan.sessions.length, 1500);
  assert.equal(new Set(plan.sessions.map((row) => row.session_id)).size, 1500);
  assert.equal(plan.counts.baseline_sessions, 300);
  assert.equal(plan.counts.account_control_sessions, 400);
  assert.equal(plan.counts.session_start_sessions, 400);
  assert.ok(plan.sessions.every((row) => row.rounds >= 1 && row.rounds <= 50));
  assert.ok(new Set(plan.sessions.map((row) => row.rounds)).size > 30);
  assert.ok(plan.sessions.some((row) => row.rounds === 1));
  for (const person of plan.personas) {
    const visits = plan.sessions.filter((row) => row.account_persona_id === person.persona_id);
    assert.equal(visits.length, 15);
    assert.ok(visits.slice(0, 3).every((row) => row.baseline && row.starting_actor_id === person.persona_id && row.handoff_mode === 'none'));
    assert.equal(visits.filter((row) => row.planned_handoff_mode === 'between_rounds').length, 2);
    assert.equal(visits.filter((row) => row.planned_handoff_mode === 'mid_round').length, 2);
  }
  assert.deepEqual(plan, buildLongitudinalPlan(personas));
});

test('operator labels preserve splits, same/cross-age changes, and boundary returns', () => {
  const plan = buildLongitudinalPlan(personas), lookup = new Map(personas.map((person) => [person.persona_id, person]));
  let childToAdult = false, adultToChild = false, ownerReturn = false;
  for (const row of plan.sessions) {
    const account = lookup.get(row.account_persona_id);
    for (const id of [row.starting_actor_id, row.replacement_actor_id, row.previous_actor_id, row.ending_actor_id].filter(Boolean)) {
      assert.equal(lookup.get(id).split, account.split);
    }
    if (row.handoff_actor_id) {
      const incoming = lookup.get(row.handoff_actor_id);
      assert.notEqual(incoming.persona_id, account.persona_id);
      assert.equal(incoming.age_group === account.age_group, row.handoff_age_relation === 'same_age_group');
      childToAdult ||= account.age_group === 'under_19' && incoming.age_group === '19_plus';
      adultToChild ||= account.age_group === '19_plus' && incoming.age_group === 'under_19';
    }
    if (row.handoff_mode === 'session_start') {
      assert.notEqual(row.starting_actor_id, account.persona_id);
      assert.notEqual(row.starting_actor_id, row.previous_actor_id);
      assert.equal(row.replacement_actor_id, null);
      assert.equal(row.boundary_operator_changed, true);
    }
    if (row.boundary_operator_changed && row.starting_actor_id === account.persona_id) ownerReturn = true;
    if (row.handoff_mode === 'between_rounds') assert.ok(row.handoff_round >= 1 && row.handoff_round < row.rounds);
  }
  assert.ok(childToAdult && adultToChild && ownerReturn);
});

test('round counts do not depend on age assignments, visit gaps or handoff choices', () => {
  const base = buildLongitudinalPlan(personas);
  const changed = buildLongitudinalPlan(personas.map((person) => ({ ...person,
    age_group: person.age_group === 'under_19' ? '19_plus' : 'under_19',
    preferred_hour: 0, visit_gap_hours: 9999,
  })));
  assert.deepEqual(base.sessions.map((row) => row.rounds), changed.sessions.map((row) => row.rounds));
  assert.deepEqual(base.personas.map((person) => person.preferred_session_round_mean), changed.personas.map((person) => person.preferred_session_round_mean));
});

test('one-round sessions remain short with an explicit effective-mode fallback', () => {
  const plan = buildLongitudinalPlan(personas, { minRounds: 1, maxRounds: 1 });
  assert.ok(plan.sessions.every((row) => row.rounds === 1));
  const converted = plan.sessions.filter((row) => row.planned_handoff_mode === 'between_rounds');
  assert.equal(converted.length, 200);
  assert.ok(converted.every((row) => row.handoff_mode === 'mid_round' && row.handoff_round === 0 &&
    row.handoff_after_selections === 0 && row.handoff_mode_fallback));
});

test('invalid limits and replacement pools are rejected', () => {
  assert.throws(() => buildLongitudinalPlan(personas, { maxRounds: 51 }), /Round limits/);
  assert.throws(() => buildLongitudinalPlan(personas, { baselineSessions: 16 }), /baselineSessions/);
  assert.throws(() => buildLongitudinalPlan(personas, { roundDistribution: 'made-up' }), /distribution/);
  assert.throws(() => buildLongitudinalPlan([personas[0]]), /No split-safe/);
});
