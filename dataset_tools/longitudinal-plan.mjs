import { createRng } from './personas.mjs';

const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
const scenarioCycle = [
  ...Array.from({ length: 4 }, () => ({ mode: 'none', group: null })),
  ...Array.from({ length: 2 }, () => ({ mode: 'session_start', group: 'same_age_group' })),
  ...Array.from({ length: 2 }, () => ({ mode: 'session_start', group: 'cross_age_group' })),
  { mode: 'between_rounds', group: 'same_age_group' },
  { mode: 'between_rounds', group: 'cross_age_group' },
  { mode: 'mid_round', group: 'same_age_group' },
  { mode: 'mid_round', group: 'cross_age_group' },
];

function shuffled(values, rng) {
  const result = [...values];
  for (let i = result.length - 1; i > 0; i -= 1) {
    const j = rng.int(0, i);
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

/** A bounded geometric distribution with no extra pile-up at maxRounds. */
export function sampleRoundCount(rng, preferredMean, minRounds = 1, maxRounds = 50,
  distribution = 'short-heavy') {
  if (distribution === 'uniform') return rng.int(minRounds, maxRounds);
  const q = 1 - 1 / Math.max(1.01, preferredMean);
  const available = maxRounds - minRounds + 1;
  const offset = Math.floor(Math.log1p(-rng() * (1 - q ** available)) / Math.log(q));
  return clamp(minRounds + offset, minRounds, maxRounds);
}

/**
 * Plan repeated real-browser visits without encoding handoffs as pauses or length.
 *
 * The default short-heavy length distribution is a simulation assumption, not a
 * measured gambling-session distribution. Length has a separate random stream
 * from scenario/operator selection and never depends on age or handoff type.
 * Controls mean account-operated sessions with no within-session switch. They
 * may still be a return to the owner after a prior guest; boundary labels retain
 * that change rather than silently labeling it as no change.
 */
export function buildLongitudinalPlan(personas, {
  seed = 393, sessionsPerUser = 15, minRounds = 1, maxRounds = 50,
  baselineSessions = 3, roundDistribution = 'short-heavy',
} = {}) {
  for (const [key, value] of Object.entries({ sessionsPerUser, minRounds, maxRounds, baselineSessions })) {
    if (!Number.isInteger(value)) throw new RangeError(`${key} must be an integer.`);
  }
  if (sessionsPerUser < 1 || baselineSessions < 0 || baselineSessions > sessionsPerUser) {
    throw new RangeError('Require positive sessionsPerUser and 0 <= baselineSessions <= sessionsPerUser.');
  }
  if (minRounds < 1 || maxRounds > 50 || minRounds > maxRounds) throw new RangeError('Round limits must satisfy 1 <= minRounds <= maxRounds <= 50.');
  if (!['short-heavy', 'uniform'].includes(roundDistribution)) throw new RangeError('Unknown round distribution.');
  if (!Array.isArray(personas) || personas.length === 0) throw new RangeError('Personas are required.');
  const people = new Map(personas.map((person) => [person.persona_id, person]));
  if (people.size !== personas.length || people.has(undefined)) throw new RangeError('Persona IDs must be unique.');
  for (const person of personas) {
    if (!['under_19', '19_plus'].includes(person.age_group)) throw new RangeError(`Invalid age group for ${person.persona_id}.`);
    if (!['train', 'validation', 'test'].includes(person.split)) throw new RangeError(`Invalid split for ${person.persona_id}.`);
  }

  const enriched = personas.map((person) => {
    const rng = createRng(`${seed}:${person.persona_id}:preferences`);
    return { ...person,
      preferred_grid_size: person.preferred_grid_size ?? rng.pick([25, 36, 49, 64]),
      preferred_session_round_mean: clamp(Math.exp(rng.normal(Math.log(8), .45)), 4, 18),
    };
  });
  const sessions = [];
  const counts = { personas: personas.length, sessions: 0, rounds: 0, baseline_sessions: 0,
    account_control_sessions: 0, session_start_sessions: 0, between_round_sessions: 0,
    mid_round_sessions: 0, one_round_fallbacks: 0, boundary_operator_changes: 0 };

  for (const account of enriched) {
    const lengthRng = createRng(`${seed}:${account.persona_id}:lengths`);
    const scenarioRng = createRng(`${seed}:${account.persona_id}:scenarios`);
    const operatorRng = createRng(`${seed}:${account.persona_id}:operators`);
    const switchRng = createRng(`${seed}:${account.persona_id}:switch-points`);
    const followups = [];
    while (followups.length < sessionsPerUser - baselineSessions) {
      followups.push(...shuffled(scenarioCycle, scenarioRng));
    }
    let previousActorId = null;
    for (let visit = 0; visit < sessionsPerUser; visit += 1) {
      const baseline = visit < baselineSessions;
      const scenario = baseline ? { mode: 'none', group: null } : followups[visit - baselineSessions];
      const rounds = sampleRoundCount(lengthRng, account.preferred_session_round_mean,
        minRounds, maxRounds, roundDistribution);
      let startingActorId = account.persona_id, replacementActorId = null, handoffActorId = null;
      let effectiveMode = scenario.mode, fallback = null;
      if (scenario.mode !== 'none') {
        let candidates = enriched.filter((person) => person.split === account.split && person.persona_id !== account.persona_id &&
          (scenario.group === 'same_age_group' ? person.age_group === account.age_group : person.age_group !== account.age_group));
        // A session-start scenario must be an actual boundary change, not a guest
        // coincidentally continuing from the previous session.
        if (scenario.mode === 'session_start') candidates = candidates.filter((person) => person.persona_id !== previousActorId);
        if (!candidates.length) throw new RangeError(`No split-safe ${scenario.group} operator for ${account.persona_id}.`);
        handoffActorId = operatorRng.pick(candidates).persona_id;
        if (scenario.mode === 'session_start') startingActorId = handoffActorId;
        else replacementActorId = handoffActorId;
      }
      // Keep the independently sampled short visit. Never lengthen it just to
      // make a between-round switch possible (that would leak the scenario).
      if (scenario.mode === 'between_rounds' && rounds === 1) {
        effectiveMode = 'mid_round';
        fallback = 'one_round_session_has_no_between_round_boundary';
      }
      const handoffRound = effectiveMode === 'between_rounds' ? switchRng.int(1, rounds - 1)
        : effectiveMode === 'mid_round' ? switchRng.int(0, rounds - 1) : null;
      const handoffAfterSelections = effectiveMode === 'mid_round'
        ? (rounds === 1 || handoffRound === rounds - 1 ? 0 : switchRng.int(0, 2)) : null;
      const endingActorId = replacementActorId ?? startingActorId;
      const previousActor = previousActorId === null ? null : people.get(previousActorId);
      const startingActor = people.get(startingActorId);
      const boundaryChanged = previousActorId !== null && previousActorId !== startingActorId;
      const row = {
        session_id: `${account.persona_id}_session_${String(visit + 1).padStart(2, '0')}`,
        account_persona_id: account.persona_id,
        split: account.split,
        visit_index: visit + 1,
        baseline,
        rounds,
        seed: `${seed}:${account.persona_id}:session:${visit + 1}`,
        starting_actor_id: startingActorId,
        replacement_actor_id: replacementActorId,
        handoff_actor_id: handoffActorId,
        previous_actor_id: previousActorId,
        ending_actor_id: endingActorId,
        account_operator_changed_at_start: startingActorId !== account.persona_id,
        boundary_operator_changed: boundaryChanged,
        boundary_change_kind: !boundaryChanged ? 'none'
          : previousActor.age_group === startingActor.age_group ? 'same_age_group' : 'cross_age_group',
        planned_handoff_mode: scenario.mode,
        handoff_mode: effectiveMode,
        handoff_age_relation: scenario.group,
        handoff_round: handoffRound,
        handoff_after_selections: handoffAfterSelections,
        handoff_mode_fallback: fallback,
      };
      sessions.push(row);
      previousActorId = endingActorId;
      counts.sessions += 1; counts.rounds += rounds;
      if (baseline) counts.baseline_sessions += 1;
      else if (scenario.mode === 'none') counts.account_control_sessions += 1;
      if (effectiveMode === 'session_start') counts.session_start_sessions += 1;
      if (effectiveMode === 'between_rounds') counts.between_round_sessions += 1;
      if (effectiveMode === 'mid_round') counts.mid_round_sessions += 1;
      if (fallback) counts.one_round_fallbacks += 1;
      if (boundaryChanged) counts.boundary_operator_changes += 1;
    }
  }
  return { personas: enriched, sessions, counts, config: {
    seed, sessionsPerUser, minRounds, maxRounds, baselineSessions, roundDistribution,
    round_count_policy: 'Age/scenario-independent per-person bounded geometric lengths (or explicitly selected uniform). Simulation assumption, not gambling research.',
    pause_policy: 'Planner schedules no pauses. Ordinary pause decisions must be independent of operator-change labels.',
    short_session_policy: 'One-round between-round scenarios become mid-round without resampling length.',
    boundary_policy: 'Compare starting actor separately against account holder and previous session ending actor; owner returns remain explicitly labeled boundary changes.',
  } };
}
