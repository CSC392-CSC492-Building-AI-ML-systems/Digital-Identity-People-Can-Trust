const mean = (values) => values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
const percentile = (values, fraction) => values.length ? [...values].sort((a, b) => a - b)[Math.floor((values.length - 1) * fraction)] : null;

/** Observed simulation statistics only. Actor/age/intent truth is excluded. */
export function sessionMetrics({ metadata, samples, actions }) {
  const moving = samples.filter((row) => row.speed_px_s > 0);
  const speeds = moving.map((row) => row.speed_px_s);
  const bets = actions.filter((row) => row.event === 'round_started').map((row) => row.bet);
  const decisions = actions.filter((row) => row.event === 'decision');
  const clicks = actions.filter((row) => row.event === 'click');
  const gaps = clicks.slice(1).map((row, index) => row.t_ms - clicks[index].t_ms);
  return {
    session_id: metadata.session_id, account_persona_id: metadata.account_persona_id,
    split: metadata.split, baseline: metadata.baseline,
    moving_speed_mean_px_s: mean(speeds), moving_speed_p95_px_s: percentile(speeds, .95),
    idle_fraction: 1 - moving.length / samples.length,
    mean_bet: mean(bets), continue_rate: decisions.length ? decisions.filter((row) => row.choice === 'continue').length / decisions.length : null,
    click_gap_mean_ms: mean(gaps), duration_ms: metadata.duration_ms,
    previous_session_gap_ms: metadata.previous_session_gap_ms,
    started_at: metadata.started_at,
  };
}

/** Enrollment summaries use baseline visits only, never future probe behavior. */
export function baselineProfiles(metrics) {
  const groups = Map.groupBy(metrics.filter((row) => row.baseline), (row) => row.account_persona_id);
  const keys = ['moving_speed_mean_px_s', 'moving_speed_p95_px_s', 'idle_fraction', 'mean_bet',
    'continue_rate', 'click_gap_mean_ms', 'duration_ms', 'previous_session_gap_ms'];
  return [...groups].map(([account, rows]) => {
    const profile = { account_persona_id: account, split: rows[0].split,
      enrollment_sessions: rows.map((row) => row.session_id),
      enrollment_cutoffs_ms: Object.fromEntries(rows.filter((row) => row.enrollment_cutoff_ms !== undefined).map((row) => [row.session_id, row.enrollment_cutoff_ms])),
      last_enrollment_at: rows.at(-1).started_at };
    for (const key of keys) {
      const values = rows.map((row) => row[key]).filter((value) => typeof value === 'number' && Number.isFinite(value));
      const average = mean(values);
      profile[key] = { mean: average, sd: values.length > 1 ? Math.sqrt(mean(values.map((value) => (value - average) ** 2))) : null };
    }
    const hours = rows.map((row) => new Date(row.started_at).getUTCHours() + new Date(row.started_at).getUTCMinutes() / 60);
    profile.mean_visit_hour_utc = (Math.atan2(mean(hours.map((h) => Math.sin(h / 24 * Math.PI * 2))),
      mean(hours.map((h) => Math.cos(h / 24 * Math.PI * 2)))) / (2 * Math.PI) * 24 + 24) % 24;
    return profile;
  });
}
