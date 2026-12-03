"""Pair current Mines windows with earlier account-holder enrollment windows.

Usage: python dataset_tools/export_longitudinal_features.py DATASET_DIRECTORY

The first three visits are enrollment candidates only when marked baseline and
operated entirely by the account holder. Later visits are paired against those
earlier windows. The existing shared feature exporter defines the 150 ms sampler
and five kinematic channels. Visit gaps, calendar times, IDs, and operator labels
never become predictor channels. Windows spanning an operator change are skipped.
"""

import argparse
from bisect import bisect_right
from collections import defaultdict
from contextlib import ExitStack
import gzip
import json
from pathlib import Path
import sys
import tempfile


_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from dataset_tools.export_features import SPLITS, cfg, read_jsonl, window_records


FEATURE_NAMES = ['velocity_px_ms', 'acceleration_px_ms2', 'jerk_px_ms3',
                 'angle_radians', 'log1p_capped_dt_ms']
EXCLUDED_FIELDS = ['previous_session_gap_ms', 'visit_gap_hours', 'preferred_hour',
                   'started_at', 'recorded_at', 'account_persona_id',
                   'actor_persona_id', 'handoff_mode', 'visit_index', 'baseline']


def _safe_id(value):
    return (isinstance(value, str) and value not in ('', '.', '..')
            and Path(value).name == value and '/' not in value and '\\' not in value)


def _load_index(dataset):
    sessions = list(read_jsonl(dataset / 'sessions.jsonl'))
    labels_by_session = {}
    actor_splits = {}
    session_ids = set()
    visits = set()
    personas_path = dataset / 'personas.json'
    personas = {}
    if personas_path.exists():
        rows = json.loads(personas_path.read_text(encoding='utf-8'))
        personas = {row['persona_id']: row for row in rows}

    for session in sessions:
        session_id = session['session_id']
        account = session['account_persona_id']
        split = session['split']
        visit = session['visit_index']
        if not _safe_id(session_id) or session_id in session_ids:
            raise ValueError(f'Unsafe or duplicate session ID: {session_id}')
        if split not in SPLITS:
            raise ValueError(f'Unknown split for {session_id}: {split}')
        if isinstance(visit, bool) or not isinstance(visit, int) or visit < 1:
            raise ValueError(f'Invalid visit_index for {session_id}.')
        if (account, visit) in visits:
            raise ValueError(f'Duplicate visit {visit} for {account}.')
        visits.add((account, visit))
        session_ids.add(session_id)
        operators = [row for row in read_jsonl(dataset / 'labels' / f'{session_id}.jsonl')
                     if row.get('event') == 'operator_start']
        if not operators or operators[0]['t_ms'] != 0:
            raise ValueError(f'{session_id}: an operator_start label at t_ms=0 is required.')
        if any(left['t_ms'] >= right['t_ms'] for left, right in zip(operators, operators[1:])):
            raise ValueError(f'{session_id}: operator times must increase strictly.')
        for operator in operators:
            if not isinstance(operator.get('under_19'), bool) or not isinstance(operator.get('operator_changed'), bool):
                raise ValueError(f'{session_id}: operator labels must be boolean.')
            if operator['operator_changed'] != (operator['actor_persona_id'] != account):
                raise ValueError(f'{session_id}: operator_changed must compare the actor with the account holder.')
        labels_by_session[session_id] = operators
        actors = {account, *(row['actor_persona_id'] for row in operators)}
        for actor in actors:
            if actor in actor_splits and actor_splits[actor] != split:
                raise ValueError(f'Persona {actor} appears in multiple splits.')
            if personas and (actor not in personas or personas[actor]['split'] != split):
                raise ValueError(f'Persona {actor} has an inconsistent assigned split.')
            actor_splits[actor] = split
    return sessions, labels_by_session


def _windows(dataset, session, operators, interval_ms, window_size, stride):
    rows = read_jsonl(dataset / 'samples' / f'{session["session_id"]}.jsonl.gz')
    return window_records(session, rows, operators, interval_ms, window_size, stride)


def _earlier(baseline, current):
    """Require enrollment before the current visit, including clocks if supplied."""
    if baseline['visit_index'] >= current['visit_index']:
        return False
    if baseline.get('start_ms') is not None and current.get('start_ms') is not None:
        return baseline['start_ms'] + baseline.get('duration_ms', 0) <= current['start_ms']
    return True


def _operator_at(operators, timestamp):
    index = bisect_right([row['t_ms'] for row in operators], timestamp) - 1
    return operators[index]


def _pair(account, current, current_window, baseline, baseline_window, target_labels):
    return {
        'account_persona_id': account,
        'session_id': current['session_id'],
        'baseline_session_id': baseline['session_id'],
        'baseline_start_ms': baseline_window['start_ms'],
        'baseline_end_ms': baseline_window['end_ms'],
        'start_ms': current_window['start_ms'],
        'end_ms': current_window['end_ms'],
        'baseline_features': baseline_window['features'],
        'features': current_window['features'],
        'labels': target_labels,
    }


def export_longitudinal_dataset(dataset_dir, interval_ms=150, window_size=cfg.WINDOW_SIZE,
                                stride=cfg.STRIDE, enrollment_sessions=3):
    """Write paired kinematic windows; return counts and explicit exclusion reports."""
    if min(interval_ms, window_size, stride, enrollment_sessions) <= 0:
        raise ValueError('Intervals, window size, stride and enrollment count must be positive.')
    dataset = Path(dataset_dir)
    manifest = json.loads((dataset / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('complete') is False:
        raise ValueError('Finish dataset recording before exporting training pairs.')
    sessions, labels = _load_index(dataset)
    grouped = defaultdict(list)
    for session in sessions:
        grouped[session['account_persona_id']].append(session)

    counts = {split: 0 for split in SPLITS}
    skipped_enrollment = []
    skipped_sessions = []
    enrollment_windows = {}
    mixed_windows = 0
    enrollment_visits_used = 0
    boundary_counts = {split: 0 for split in SPLITS}
    skipped_boundaries = []

    # Stage all outputs before replacing any previous successful export.
    with tempfile.TemporaryDirectory(prefix='.longitudinal-export-', dir=dataset) as temporary:
        temporary = Path(temporary)
        with ExitStack() as stack:
            streams = {split: stack.enter_context(gzip.open(temporary / f'{split}.jsonl.gz', 'wt', encoding='utf-8'))
                       for split in SPLITS}
            boundary_streams = {split: stack.enter_context(gzip.open(temporary / f'boundary-{split}.jsonl.gz', 'wt', encoding='utf-8'))
                                for split in SPLITS}
            for account in sorted(grouped):
                visits = sorted(grouped[account], key=lambda row: row['visit_index'])
                # At most fifteen visit windows per account are retained; this
                # avoids reparsing dense sample files for the two pairing tasks.
                visit_windows = {
                    session['session_id']: list(_windows(dataset, session, labels[session['session_id']],
                                                       interval_ms, window_size, stride))
                    for session in visits
                }
                baseline_pool = []
                for session in visits:
                    if session['visit_index'] > enrollment_sessions:
                        continue
                    session_id = session['session_id']
                    operators = labels[session_id]
                    if not session.get('baseline'):
                        skipped_enrollment.append({'session_id': session_id, 'reason': 'not_marked_baseline'})
                        continue
                    if any(row['actor_persona_id'] != account or row['operator_changed'] for row in operators):
                        skipped_enrollment.append({'session_id': session_id, 'reason': 'not_account_holder_only'})
                        continue
                    clean = [window for window in visit_windows[session_id]
                             if not window['labels']['mixed_operator'] and window['labels']['operator_changed'] is False]
                    if not clean:
                        skipped_enrollment.append({'session_id': session_id, 'reason': 'no_full_enrollment_window'})
                        continue
                    enrollment_visits_used += 1
                    baseline_pool.extend((session, window) for window in clean)
                enrollment_windows[account] = len(baseline_pool)
                # Interleave enrollment visits so even a single short probe
                # does not use only the earliest visit as its reference.
                by_enrollment_visit = defaultdict(list)
                for baseline in baseline_pool:
                    by_enrollment_visit[baseline[0]['session_id']].append(baseline)
                if by_enrollment_visit:
                    baseline_pool = [group[index]
                                     for index in range(max(map(len, by_enrollment_visit.values())))
                                     for group in by_enrollment_visit.values() if index < len(group)]
                pair_index = 0
                for session in visits:
                    if session['visit_index'] <= enrollment_sessions:
                        continue
                    session_id = session['session_id']
                    if session.get('baseline'):
                        skipped_sessions.append({'session_id': session_id, 'reason': 'baseline_after_enrollment_period'})
                        continue
                    eligible = [(base_session, window) for base_session, window in baseline_pool if _earlier(base_session, session)]
                    if not eligible:
                        skipped_sessions.append({'session_id': session_id, 'reason': 'no_earlier_account_holder_baseline'})
                        continue
                    produced = 0
                    for window in visit_windows[session_id]:
                        if window['labels']['mixed_operator']:
                            mixed_windows += 1
                            continue
                        base_session, baseline = eligible[pair_index % len(eligible)]
                        pair_index += 1
                        row = _pair(account, session, window, base_session, baseline,
                                    {key: window['labels'][key] for key in ('under_19', 'operator_changed')})
                        streams[session['split']].write(json.dumps(row, separators=(',', ':'), allow_nan=False) + '\n')
                        counts[session['split']] += 1
                        produced += 1
                    if not produced:
                        skipped_sessions.append({'session_id': session_id, 'reason': 'no_clean_full_current_window'})

                for previous, current in zip(visits, visits[1:]):
                    current_id, previous_id = current['session_id'], previous['session_id']
                    if current['visit_index'] != previous['visit_index'] + 1 or not _earlier(previous, current):
                        skipped_boundaries.append({'session_id': current_id, 'reason': 'missing_or_nonchronological_preceding_visit'})
                        continue
                    ending_actor = labels[previous_id][-1]['actor_persona_id']
                    starting_operator = labels[current_id][0]
                    starting_actor = starting_operator['actor_persona_id']
                    changed = ending_actor != starting_actor
                    if 'boundary_operator_changed' in current and current['boundary_operator_changed'] != changed:
                        raise ValueError(f'{current_id}: boundary_operator_changed disagrees with recorded actors.')
                    prior_windows = [window for window in visit_windows[previous_id]
                                     if not window['labels']['mixed_operator'] and
                                     _operator_at(labels[previous_id], window['start_ms'])['actor_persona_id'] == ending_actor]
                    current_windows = [window for window in visit_windows[current_id]
                                       if not window['labels']['mixed_operator'] and
                                       _operator_at(labels[current_id], window['start_ms'])['actor_persona_id'] == starting_actor]
                    if not prior_windows or not current_windows:
                        skipped_boundaries.append({'session_id': current_id,
                                                   'reason': 'no_full_window_for_preceding_final_or_current_initial_actor'})
                        continue
                    row = _pair(account, current, current_windows[0], previous, prior_windows[-1],
                                {'under_19': starting_operator['under_19'], 'operator_changed': changed})
                    boundary_streams[current['split']].write(json.dumps(row, separators=(',', ':'), allow_nan=False) + '\n')
                    boundary_counts[current['split']] += 1

        metadata = {
            'source_schema_version': manifest.get('schema_version'),
            'source': 'synthetic-persona browser recordings; no validation of real age prediction',
            'sample_interval_ms': interval_ms, 'window_size': window_size, 'stride': stride,
            'counts': counts, 'sessions_seen': len(sessions), 'accounts_seen': len(grouped),
            'enrollment_sessions_per_account': enrollment_sessions,
            'enrollment_visits_used': enrollment_visits_used,
            'enrollment_windows_per_account': enrollment_windows,
            'skipped_enrollment': skipped_enrollment, 'skipped_sessions': skipped_sessions,
            'mixed_windows_skipped': mixed_windows,
            'boundary_counts': boundary_counts,
            'skipped_boundaries': skipped_boundaries,
            'features': FEATURE_NAMES,
            'predictor_fields': ['baseline_features', 'features'],
            'excluded_session_fields': EXCLUDED_FIELDS,
            'normalization_canvas': [cfg.CANVAS_NORM_WIDTH, cfg.CANVAS_NORM_HEIGHT],
            'max_delta_t_ms': cfg.MAX_DELTA_T_MS,
            'normalization': 'No fitted standardization; fit feature means/stds from training pairs only.',
            'pairing': 'One pair per clean current window; deterministic round-robin among eligible earlier enrollment windows.',
            'baseline_policy': 'Only baseline=true, account-holder-only visits with visit_index <= enrollment_sessions; strictly earlier than current visit.',
            'target_policy': 'operator_changed means active operator differs from the enrolled account holder, including a replacement from t_ms=0.',
            'boundary_policy': 'boundary_pairs compare last pure window of preceding final actor with first pure window of current initial actor. Their operator_changed label compares those two identities, including returns to the account holder.',
            'split_policy': 'Preserve supplied persona splits and reject any account/operator crossing splits.',
        }
        (temporary / 'metadata.json').write_text(json.dumps(metadata, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        out = dataset / 'model_pairs'
        out.mkdir(exist_ok=True)
        for name in [*(f'{split}.jsonl.gz' for split in SPLITS), 'metadata.json']:
            (temporary / name).replace(out / name)
        boundary_out = dataset / 'boundary_pairs'
        boundary_out.mkdir(exist_ok=True)
        for split in SPLITS:
            (temporary / f'boundary-{split}.jsonl.gz').replace(boundary_out / f'{split}.jsonl.gz')
        (boundary_out / 'metadata.json').write_text(json.dumps({
            'counts': boundary_counts, 'skipped_boundaries': skipped_boundaries,
            'sample_interval_ms': interval_ms, 'window_size': window_size, 'stride': stride,
            'features': FEATURE_NAMES, 'predictor_fields': ['baseline_features', 'features'],
            'excluded_session_fields': EXCLUDED_FIELDS,
            'target_policy': metadata['boundary_policy'],
            'normalization': metadata['normalization'],
            'split_policy': metadata['split_policy'],
        }, indent=2) + '\n', encoding='utf-8')
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--interval-ms', type=int, default=150)
    parser.add_argument('--window-size', type=int, default=cfg.WINDOW_SIZE)
    parser.add_argument('--stride', type=int, default=cfg.STRIDE)
    parser.add_argument('--enrollment-sessions', type=int, default=3)
    args = parser.parse_args()
    result = export_longitudinal_dataset(args.dataset, args.interval_ms, args.window_size,
                                         args.stride, args.enrollment_sessions)
    print(json.dumps({'counts': result['counts'], 'skipped_sessions': len(result['skipped_sessions']),
                      'skipped_enrollment': len(result['skipped_enrollment']),
                      'boundary_counts': result['boundary_counts']}))


if __name__ == '__main__':
    main()
