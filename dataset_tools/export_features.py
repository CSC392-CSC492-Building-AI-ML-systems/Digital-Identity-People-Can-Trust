"""Export synthetic Mines paths with the same kinematics as live modelVF.

Usage: python dataset_tools/export_features.py /path/to/generated-dataset

The dense reconstruction stream is sampled on 150 ms clock ticks using the
latest known position. Rounded stationary positions are skipped, retaining idle
time in the next moving point's delta. This approximates the live frontend's
setInterval sampler rather than assuming a dense 50 Hz stream is model input.
Derivatives continue across pauses and operator changes, as in live telemetry.
Windows spanning an operator change receive mixed labels and should be excluded
from binary supervised training or evaluated separately as transition windows.
"""

import argparse
from bisect import bisect_right
import gzip
import importlib.util
import json
import math
from pathlib import Path


_FEATURE_FILE = Path(__file__).resolve().parents[1] / 'modelVF/pre_training/features.py'
_SPEC = importlib.util.spec_from_file_location('mines_shared_kinematics', _FEATURE_FILE)
_SHARED = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_SHARED)
compute_kinematic_step = _SHARED.compute_kinematic_step
cfg = _SHARED.cfg
SPLITS = ('train', 'validation', 'test')


def read_jsonl(path):
    opener = gzip.open if str(path).endswith('.gz') else open
    with opener(path, 'rt', encoding='utf-8') as stream:
        for number, line in enumerate(stream, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f'{path}:{number}: invalid JSON') from error


def sampled_points(rows, interval_ms=150):
    """Yield (x,y,tick_ms), retaining the latest dense sample at each clock tick."""
    if interval_ms <= 0:
        raise ValueError('Sample interval must be positive.')
    latest = None
    previous_position = None
    previous_t = -math.inf
    tick = 0
    for row in rows:
        if row.get('event') != 'sample':
            continue
        t, x, y = float(row['t_ms']), float(row['x']), float(row['y'])
        if not all(math.isfinite(value) for value in (t, x, y)) or t < 0:
            raise ValueError('Samples must contain finite coordinates and nonnegative times.')
        if t < previous_t:
            raise ValueError('Samples must be ordered by t_ms.')
        previous_t = t
        while tick < t:
            if latest is not None and latest != previous_position:
                yield (*latest, tick)
                previous_position = latest
            tick += interval_ms
        # Match Math.round for nonnegative viewport coordinates.
        latest = (math.floor(x + 0.5), math.floor(y + 0.5))
    if latest is not None and tick == previous_t and latest != previous_position:
        yield (*latest, tick)


def kinematic_steps(points, viewport):
    state = {'last_x': None, 'last_y': None, 'last_ts': None, 'last_v': 0.0, 'last_a': 0.0}
    for x, y, timestamp in points:
        previous_ts = state['last_ts']
        features, next_state, status = compute_kinematic_step(
            x, y, timestamp, **state,
            width=viewport['width'], height=viewport['height'],
        )
        if status in ('first_point', 'ok'):
            state = next_state
        if status == 'ok':
            yield {'start_ms': previous_ts, 'end_ms': timestamp, 'features': features}
        elif status != 'first_point':
            raise ValueError(f'Synthetic sample rejected by shared kinematics: {status}')


def labels_for_window(labels, start_ms, end_ms):
    times = [label['t_ms'] for label in labels]
    first_index = bisect_right(times, start_ms) - 1
    last_index = bisect_right(times, end_ms) - 1
    if first_index < 0:
        raise ValueError('Every stream must have an operator_start label at t_ms=0.')
    active = labels[first_index:last_index + 1]
    mixed = len({label['actor_persona_id'] for label in active}) > 1
    return {
        'under_19': None if mixed else active[0]['under_19'],
        'operator_changed': None if mixed else active[0]['operator_changed'],
        'mixed_operator': mixed,
    }


def window_records(session, rows, labels, interval_ms=150,
                   window_size=cfg.WINDOW_SIZE, stride=cfg.STRIDE):
    if window_size <= 0 or stride <= 0:
        raise ValueError('Window size and stride must be positive.')
    viewport = session['viewport']
    if any(not math.isfinite(float(viewport[key])) or float(viewport[key]) <= 0
           for key in ('width', 'height')):
        raise ValueError('Viewport dimensions must be positive finite numbers.')
    labels = [label for label in labels if label.get('event') == 'operator_start']
    if not labels or labels[0]['t_ms'] != 0:
        raise ValueError('Every stream must have an operator_start label at t_ms=0.')
    if any(a['t_ms'] >= b['t_ms'] for a, b in zip(labels, labels[1:])):
        raise ValueError('Operator labels must have strictly increasing times.')
    steps = list(kinematic_steps(sampled_points(rows, interval_ms), viewport))
    for offset in range(0, len(steps) - window_size + 1, stride):
        window = steps[offset:offset + window_size]
        start_ms, end_ms = window[0]['start_ms'], window[-1]['end_ms']
        yield {
            'session_id': session['session_id'],
            'account_persona_id': session['account_persona_id'],
            'start_ms': start_ms,
            'end_ms': end_ms,
            'features': [step['features'] for step in window],
            'labels': labels_for_window(labels, start_ms, end_ms),
        }


def export_dataset(dataset_dir, interval_ms=150, window_size=cfg.WINDOW_SIZE,
                   stride=cfg.STRIDE):
    dataset_dir = Path(dataset_dir)
    manifest = json.loads((dataset_dir / 'manifest.json').read_text(encoding='utf-8'))
    sessions = list(read_jsonl(dataset_dir / 'sessions.jsonl'))
    all_labels = {}
    persona_splits = {}
    session_ids = set()
    for session in sessions:
        session_id, split = session['session_id'], session['split']
        if split not in SPLITS:
            raise ValueError(f'Unknown split: {split}')
        if Path(session_id).name != session_id or session_id in session_ids:
            raise ValueError(f'Unsafe or duplicate session ID: {session_id}')
        session_ids.add(session_id)
        labels = list(read_jsonl(dataset_dir / 'labels' / f'{session_id}.jsonl'))
        all_labels[session_id] = labels
        actors = {session['account_persona_id']}
        actors.update(label['actor_persona_id'] for label in labels
                      if label.get('event') == 'operator_start')
        for actor in actors:
            if actor in persona_splits and persona_splits[actor] != split:
                raise ValueError(f'Persona {actor} appears in multiple splits.')
            persona_splits[actor] = split

    out = dataset_dir / 'model_windows'
    out.mkdir(exist_ok=True)
    counts = {split: 0 for split in SPLITS}
    streams = {split: gzip.open(out / f'{split}.jsonl.gz', 'wt', encoding='utf-8')
               for split in SPLITS}
    try:
        for session in sessions:
            session_id, split = session['session_id'], session['split']
            rows = read_jsonl(dataset_dir / 'samples' / f'{session_id}.jsonl.gz')
            for record in window_records(session, rows, all_labels[session_id],
                                         interval_ms, window_size, stride):
                streams[split].write(json.dumps(record, separators=(',', ':'), allow_nan=False) + '\n')
                counts[split] += 1
    finally:
        for stream in streams.values():
            stream.close()
    metadata = {
        'source_schema_version': manifest.get('schema_version'),
        'source': 'synthetic Ghost Cursor Mines data; not measured human age evidence',
        'sample_interval_ms': interval_ms,
        'window_size': window_size,
        'stride': stride,
        'counts': counts,
        'features': ['velocity_px_ms', 'acceleration_px_ms2', 'jerk_px_ms3',
                     'angle_radians', 'log1p_capped_dt_ms'],
        'excluded_session_fields': ['previous_session_gap_ms', 'visit_gap_hours',
                                    'preferred_hour', 'started_at', 'recorded_at'],
        'normalization_canvas': [cfg.CANVAS_NORM_WIDTH, cfg.CANVAS_NORM_HEIGHT],
        'max_delta_t_ms': cfg.MAX_DELTA_T_MS,
        'sampler': 'latest dense point on fixed ticks; rounded stationary positions skipped',
        'derivatives': 'Continuous across pauses and operator changes, as in live inference.',
        'transition_labels': 'mixed_operator windows have null binary labels; exclude from binary training.',
        'split_policy': 'Preserve supplied splits; reject actors appearing in multiple splits.',
    }
    (out / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--interval-ms', type=int, default=150)
    parser.add_argument('--window-size', type=int, default=cfg.WINDOW_SIZE)
    parser.add_argument('--stride', type=int, default=cfg.STRIDE)
    args = parser.parse_args()
    if min(args.interval_ms, args.window_size, args.stride) <= 0:
        parser.error('Interval, window size, and stride must be positive.')
    result = export_dataset(args.dataset, args.interval_ms, args.window_size, args.stride)
    print(json.dumps(result['counts']))


if __name__ == '__main__':
    main()
