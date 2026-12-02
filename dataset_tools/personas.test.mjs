import assert from 'node:assert/strict';
import test from 'node:test';
import { buildPersonas, createRng } from './personas.mjs';

test('seeded generation is reproducible and different seeds change personas', () => {
  assert.deepEqual(buildPersonas(392), buildPersonas(392));
  assert.notDeepEqual(buildPersonas(392), buildPersonas(393));
  const left = createRng('repeatable');
  const right = createRng('repeatable');
  assert.deepEqual(Array.from({ length: 20 }, () => left()), Array.from({ length: 20 }, () => right()));
});

test('exact age balance and disjoint persona splits are established before sessions', () => {
  const personas = buildPersonas();
  assert.equal(personas.length, 100);
  assert.equal(new Set(personas.map((persona) => persona.persona_id)).size, 100);
  for (const group of ['under_19', '19_plus']) {
    const cohort = personas.filter((persona) => persona.age_group === group);
    assert.equal(cohort.length, 50);
    for (const [split, count] of [['train', 35], ['validation', 5], ['test', 10]]) {
      assert.equal(cohort.filter((persona) => persona.split === split).length, count);
    }
    for (const persona of cohort) {
      assert.ok(Number.isInteger(persona.age));
      assert.ok(group === 'under_19' ? persona.age >= 12 && persona.age < 19 : persona.age >= 19 && persona.age <= 70);
    }
  }
});

test('behavior parameters have valid ranges and age groups overlap', () => {
  const personas = buildPersonas();
  for (const persona of personas) {
    assert.ok(persona.mouse_speed_px_s >= 250 && persona.mouse_speed_px_s <= 1100);
    assert.ok(persona.preferred_hour >= 0 && persona.preferred_hour < 24);
    assert.ok(persona.visit_gap_hours > 0 && persona.visit_jitter_hours > 0);
    assert.ok(persona.think_ms > 0 && persona.click_hold_ms > 0);
    for (const field of ['misclick_probability', 'continue_probability', 'bet_fraction', 'within_person_jitter']) {
      assert.ok(persona[field] > 0 && persona[field] < 1);
    }
  }
  for (const field of ['mouse_speed_px_s', 'misclick_probability', 'continue_probability', 'visit_gap_hours']) {
    const minors = personas.filter((persona) => persona.age_group === 'under_19').map((persona) => persona[field]);
    const adults = personas.filter((persona) => persona.age_group === '19_plus').map((persona) => persona[field]);
    assert.ok(Math.max(...minors) > Math.min(...adults), field);
    assert.ok(Math.max(...adults) > Math.min(...minors), field);
  }
});

test('random helpers expose inclusive integer bounds and finite normal samples', () => {
  const rng = createRng(1);
  const samples = Array.from({ length: 100 }, () => rng.int(1, 2));
  assert.deepEqual(new Set(samples), new Set([1, 2]));
  assert.equal(rng.int(7, 7), 7);
  assert.equal(rng.pick(['only']), 'only');
  assert.throws(() => rng.pick([]), RangeError);
  for (let i = 0; i < 100; i += 1) assert.ok(Number.isFinite(rng.normal(10, 2)));
});

test('neutral age-effect ablation preserves identities and independent traits', () => {
  const scenario = buildPersonas(392);
  const neutral = buildPersonas(392, { ageEffects: 'neutral' });
  assert.deepEqual(neutral, buildPersonas(392, { ageEffects: 'neutral' }));
  assert.throws(() => buildPersonas(392, { ageEffects: 'invalid' }), RangeError);
  for (let index = 0; index < scenario.length; index += 1) {
    const { misclick_probability: scenarioError, continue_probability: scenarioContinue, ...scenarioOther } = scenario[index];
    const { misclick_probability: neutralError, continue_probability: neutralContinue, ...neutralOther } = neutral[index];
    assert.deepEqual(neutralOther, scenarioOther);
    if (scenario[index].age_group === 'under_19') {
      assert.ok(neutralError <= scenarioError);
      assert.ok(neutralContinue <= scenarioContinue);
    } else {
      assert.ok(neutralError >= scenarioError);
      assert.ok(neutralContinue >= scenarioContinue);
    }
  }
  const mean = (cohort, field) => cohort.reduce((sum, item) => sum + item[field], 0) / cohort.length;
  for (const group of ['under_19', '19_plus']) {
    const original = scenario.filter((persona) => persona.age_group === group);
    const ablated = neutral.filter((persona) => persona.age_group === group);
    assert.notEqual(mean(original, 'misclick_probability'), mean(ablated, 'misclick_probability'));
    assert.notEqual(mean(original, 'continue_probability'), mean(ablated, 'continue_probability'));
  }
});
