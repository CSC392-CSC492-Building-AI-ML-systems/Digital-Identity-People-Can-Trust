import { createRng } from './personas.mjs';

const clamp = (value, low, high) => Math.max(low, Math.min(high, value));

/**
 * Pause scenarios, not measured human pause distributions.
 * Neither age nor operator/handoff labels are inspected here. The caller must
 * use these same pause opportunities for unchanged and changed operators.
 */
export function drawPause(persona, rng, { phase = 'decision', thinkMultiplier = 1 } = {}) {
  if (!['decision', 'between_rounds'].includes(phase)) {
    throw new RangeError('Pause phase must be decision or between_rounds.');
  }
  const baseThink = persona.think_ms ?? 650;
  if (!Number.isFinite(baseThink) || baseThink <= 0 || !Number.isFinite(thinkMultiplier) || thinkMultiplier <= 0) {
    throw new RangeError('Think duration and multiplier must be positive finite numbers.');
  }
  // Ordinary play includes occasional longer rests at both kinds of opportunity.
  // Session/operator changes have no dedicated pause or pause probability.
  const restProbability = phase === 'between_rounds' ? 0.12 : 0.06;
  const isRest = rng() < restProbability;
  const duration = isRest
    ? rng.uniform(2000, 6000)
    : baseThink * thinkMultiplier * (phase === 'between_rounds' ? 1.25 : 1) * Math.exp(rng.normal(0, 0.28));
  return {
    duration_ms: Math.round(clamp(duration, 100, isRest ? 6000 : 4000)),
    kind: isRest ? 'rest' : 'think',
  };
}

/**
 * A persona's behavior varies modestly from visit to visit. Seeds may identify
 * a visit, but the distributions never condition on its age/handoff category.
 */
export function createBehaviorPolicy(persona, seed) {
  const rng = createRng(seed);
  const jitter = persona.within_person_jitter ?? 0.12;
  if (!Number.isFinite(jitter) || jitter < 0 || jitter > 1) {
    throw new RangeError('within_person_jitter must be between 0 and 1.');
  }
  const speedMultiplier = clamp(Math.exp(rng.normal(0, jitter)), 0.65, 1.5);
  const thinkMultiplier = clamp(Math.exp(rng.normal(0, jitter)), 0.65, 1.6);
  const betMultiplier = clamp(Math.exp(rng.normal(0, jitter)), 0.7, 1.4);
  const baseThink = persona.think_ms ?? 650;
  if (!Number.isFinite(baseThink) || baseThink <= 0) {
    throw new RangeError('think_ms must be a positive finite number.');
  }
  return {
    speedMultiplier,
    thinkMultiplier,
    betMultiplier,
    decisionPause: () => drawPause(persona, rng, { phase: 'decision', thinkMultiplier }),
    betweenRoundPause: () => drawPause(persona, rng, { phase: 'between_rounds', thinkMultiplier }),
    typingDelayMs: () => Math.round(clamp((baseThink / 7) * thinkMultiplier * Math.exp(rng.normal(0, 0.1)), 35, 200)),
  };
}
