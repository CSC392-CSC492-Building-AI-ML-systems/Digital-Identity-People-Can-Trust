/**
 * Reproducible synthetic personas for the Mines dataset.
 *
 * Every behavioral value is a simulation assumption, not an age diagnostic.
 * The supplied .128/.076 error figures are scenario centers only: their
 * original small study does not establish per-click rates for all under-19s.
 * Here a misclick trial is one intended target selection, not a mouse event.
 */

const clamp = (value, low, high) => Math.max(low, Math.min(high, value));

/** Seeded PRNG with convenient distribution helpers; int bounds are inclusive. */
export function createRng(seed = 392) {
  // Hash strings and numeric seeds consistently without depending on Math.random.
  let state = 2166136261;
  for (const char of String(seed)) {
    state = Math.imul(state ^ char.charCodeAt(0), 16777619) >>> 0;
  }
  const rng = () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
  rng.uniform = (low, high) => low + (high - low) * rng();
  rng.int = (low, high) => Math.floor(rng.uniform(low, high + 1));
  rng.pick = (values) => {
    if (values.length === 0) throw new RangeError('Cannot choose from an empty array.');
    return values[rng.int(0, values.length - 1)];
  };
  rng.normal = (mean = 0, sd = 1) => {
    const magnitude = Math.sqrt(-2 * Math.log(1 - rng()));
    return mean + sd * magnitude * Math.cos(2 * Math.PI * rng());
  };
  return rng;
}

function shuffle(values, rng) {
  for (let i = values.length - 1; i > 0; i -= 1) {
    const other = rng.int(0, i);
    [values[i], values[other]] = [values[other], values[i]];
  }
  return values;
}

/** Exactly 100 personas: 50 aged 12–18, 50 aged 19–70; no real people. */
export function buildPersonas(seed = 392, { ageEffects = 'scenario' } = {}) {
  if (!['scenario', 'neutral'].includes(ageEffects)) {
    throw new RangeError('ageEffects must be scenario or neutral.');
  }
  const rng = createRng(seed);
  const personas = [];
  for (const under19 of [true, false]) {
    // Split by persona before any session/handoff generation. Each age group
    // contributes 35 training, 5 validation, and 10 test personas.
    const splits = shuffle([
      ...Array(35).fill('train'),
      ...Array(5).fill('validation'),
      ...Array(10).fill('test'),
    ], rng);
    for (let index = 0; index < 50; index += 1) {
      const low = under19 ? 12 : 19;
      const high = under19 ? 18 : 70;
      const age = index === 0 ? low : index === 1 ? high : rng.int(low, high);
      personas.push({
        persona_id: `persona_${String(personas.length + 1).padStart(3, '0')}`,
        age,
        age_group: under19 ? 'under_19' : '19_plus',
        split: splits[index],
        // Motor parameters have the same overlapping distribution at every age.
        mouse_speed_px_s: clamp(Math.exp(rng.normal(Math.log(550), 0.38)), 250, 1100),
        path_spread_px: rng.uniform(12, 70),
        think_ms: Math.exp(rng.normal(Math.log(650), 0.55)),
        click_hold_ms: clamp(rng.normal(95, 25), 35, 190),
        // Neutral ablation consumes identical random draws while removing the
        // two age-conditioned centers; identities and all other traits match.
        misclick_probability: clamp(rng.normal(ageEffects === 'neutral' ? 0.102 : under19 ? 0.128 : 0.076, 0.065), 0.005, 0.35),
        continue_probability: clamp(rng.normal(ageEffects === 'neutral' ? 0.64 : under19 ? 0.70 : 0.58, 0.16), 0.15, 0.95),
        bet_fraction: clamp(Math.exp(rng.normal(Math.log(0.025), 0.65)), 0.003, 0.15),
        bet_variability: rng.uniform(0.12, 0.65),
        // Visit behavior deliberately has no age dependence. Session changes
        // should be judged against an individual's history, not an age stereotype.
        preferred_hour: rng.uniform(0, 24),
        visit_gap_hours: Math.exp(rng.normal(Math.log(24), 0.65)),
        visit_jitter_hours: rng.uniform(0.5, 4),
        within_person_jitter: rng.uniform(0.06, 0.22),
      });
    }
  }
  return personas;
}
