import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildPersonas } from './personas.mjs';
import { simulateSession } from './simulate.mjs';

const personas = buildPersonas(392);
const account = personas[0];
const replacement = personas.find((p) => p.split === account.split && p.age_group !== account.age_group);
const options = { account, replacement, sessionId: 'test', seed: 'test', startMs: Date.UTC(2026, 0, 1),
  visitIndex: 4, rounds: 4, sampleMs: 20 };

test('paths, decisions and handoffs are deterministic and scoped to Mines', () => {
  const first = simulateSession(options);
  assert.deepEqual(first, simulateSession(options));
  assert.equal(first.truth.handoff, true);
  assert.equal(first.truth.handoff_kind, 'cross_age_group');
  assert.ok(first.truth.handoff_ms > 0 && first.truth.handoff_ms < first.metadata.duration_ms);
  const scope = first.metadata.layout.game;
  for (const [index, sample] of first.samples.entries()) {
    assert.equal(sample.t_ms, index * 20);
    assert.ok(sample.x >= scope.x && sample.x <= scope.x + scope.width);
    assert.ok(sample.y >= scope.y && sample.y <= scope.y + scope.height);
    assert.equal('actor_persona_id' in sample, false);
    if (index > 0) {
      const previous = first.samples[index - 1];
      assert.ok(Math.abs(sample.speed_px_s - Math.hypot(sample.x - previous.x, sample.y - previous.y) / .02) < 1e-7);
    }
  }
});

test('handoffs are guaranteed even after early losses and baseline stays unchanged', () => {
  for (let seed = 0; seed < 20; seed += 1) {
    const generated = simulateSession({ ...options, seed, rounds: 3 });
    assert.equal(generated.truth.handoff, true);
  }
  const baseline = simulateSession({ ...options, replacement: null, baseline: true });
  assert.equal(baseline.labels.filter((row) => row.event === 'operator_start').length, 1);
  assert.equal(baseline.truth.handoff, false);
});
