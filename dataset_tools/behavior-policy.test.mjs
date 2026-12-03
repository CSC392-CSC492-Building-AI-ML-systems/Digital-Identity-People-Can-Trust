import assert from 'node:assert/strict';
import test from 'node:test';
import { createRng } from './personas.mjs';
import { createBehaviorPolicy, drawPause } from './behavior-policy.mjs';

const persona = { persona_id: 'original', age: 14, age_group: 'under_19', think_ms: 650, within_person_jitter: 0.12 };

function trace(policy, count = 100) {
  return {
    speed: policy.speedMultiplier, think: policy.thinkMultiplier, bet: policy.betMultiplier,
    observations: Array.from({ length: count }, () => [policy.decisionPause(), policy.betweenRoundPause(), policy.typingDelayMs()]),
  };
}

test('age, identity, and handoff flags cannot change the pause distribution', () => {
  const original = trace(createBehaviorPolicy({ ...persona, handoff: false, operator_changed: false }, 'same-visit'));
  const relabeled = trace(createBehaviorPolicy({ ...persona, persona_id: 'replacement', age: 55, age_group: '19_plus', handoff: true, operator_changed: true }, 'same-visit'));
  assert.deepEqual(original, relabeled);
});

test('ordinary play has both short thinking pauses and longer rests', () => {
  const policy = createBehaviorPolicy(persona, 'ordinary-play');
  const decisions = Array.from({ length: 10000 }, () => policy.decisionPause());
  const betweenRounds = Array.from({ length: 10000 }, () => policy.betweenRoundPause());
  for (const rows of [decisions, betweenRounds]) {
    assert.ok(rows.some((row) => row.kind === 'think' && row.duration_ms < 1000));
    assert.ok(rows.some((row) => row.kind === 'rest' && row.duration_ms > 2000));
    assert.ok(rows.every((row) => Number.isInteger(row.duration_ms) && row.duration_ms >= 100 && row.duration_ms <= 6000));
  }
  const restRate = (rows) => rows.filter((row) => row.kind === 'rest').length / rows.length;
  assert.ok(restRate(decisions) > 0.04 && restRate(decisions) < 0.08);
  assert.ok(restRate(betweenRounds) > 0.09 && restRate(betweenRounds) < 0.15);
});

test('visit variation is reproducible, moderate, and changes across visit seeds', () => {
  assert.deepEqual(trace(createBehaviorPolicy(persona, 1)), trace(createBehaviorPolicy(persona, 1)));
  assert.notDeepEqual(trace(createBehaviorPolicy(persona, 1)), trace(createBehaviorPolicy(persona, 2)));
  const policies = Array.from({ length: 300 }, (_, index) => createBehaviorPolicy(persona, index));
  assert.ok(policies.some((policy) => policy.speedMultiplier < 1));
  assert.ok(policies.some((policy) => policy.speedMultiplier > 1));
  for (const policy of policies) {
    assert.ok(policy.speedMultiplier >= .65 && policy.speedMultiplier <= 1.5);
    assert.ok(policy.betMultiplier >= .7 && policy.betMultiplier <= 1.4);
    assert.ok(policy.thinkMultiplier >= .65 && policy.thinkMultiplier <= 1.6);
    assert.ok(Number.isInteger(policy.typingDelayMs()));
  }
});

test('drawPause validates its explicit inputs', () => {
  assert.throws(() => drawPause(persona, createRng(1), { phase: 'handoff' }), RangeError);
  assert.throws(() => createBehaviorPolicy({ think_ms: -1 }, 1), RangeError);
  assert.throws(() => createBehaviorPolicy({ ...persona, within_person_jitter: 2 }, 1), RangeError);
});
