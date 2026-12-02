"""Tests for model compatibility, time sampling, handoff labels, and split safety."""

import gzip
import json
import math
from pathlib import Path
import tempfile
import unittest

from dataset_tools.export_features import export_dataset, sampled_points, window_records


def labels(actor='p1', changed=False, time=0, under=False):
    return {'event': 'operator_start', 't_ms': time, 'actor_persona_id': actor,
            'under_19': under, 'operator_changed': changed}


def samples(end=4000):
    return [{'event': 'sample', 't_ms': t, 'x': 10 + t / 20, 'y': 40}
            for t in range(0, end + 1, 20)]


SESSION = {'session_id': 's1', 'account_persona_id': 'p1', 'split': 'train',
           'viewport': {'width': 1920, 'height': 1080}}


class ExportFeaturesTest(unittest.TestCase):
    def test_sampler_uses_clock_ticks_and_preserves_idle_delta(self):
        rows = [
            {'event': 'sample', 't_ms': 0, 'x': 10, 'y': 10},
            {'event': 'sample', 't_ms': 140, 'x': 20.6, 'y': 10},
            {'event': 'sample', 't_ms': 160, 'x': 30, 'y': 10},
            {'event': 'sample', 't_ms': 300, 'x': 30, 'y': 10},
            {'event': 'sample', 't_ms': 600, 'x': 30, 'y': 10},
            {'event': 'sample', 't_ms': 740, 'x': 40, 'y': 10},
            {'event': 'sample', 't_ms': 760, 'x': 50, 'y': 10},
        ]
        self.assertEqual(list(sampled_points(rows)),
                         [(10, 10, 0), (21, 10, 150), (30, 10, 300), (40, 10, 750)])

    def test_features_use_shared_units_and_do_not_include_labels(self):
        records = list(window_records(SESSION, samples(), [labels()]))
        self.assertTrue(records)
        first = records[0]
        self.assertEqual(len(first['features']), 16)
        self.assertEqual(len(first['features'][0]), 5)
        self.assertAlmostEqual(first['features'][0][0], 7 / 150)
        self.assertAlmostEqual(first['features'][0][4], math.log1p(150))
        self.assertEqual(first['labels'], {'under_19': False, 'operator_changed': False,
                                           'mixed_operator': False})

    def test_handoff_crossing_windows_are_marked_mixed(self):
        operators = [labels(), labels('p2', True, 1200, True)]
        records = list(window_records(SESSION, samples(), operators,
                                      window_size=4, stride=1))
        mixed = [row for row in records if row['labels']['mixed_operator']]
        self.assertTrue(mixed)
        self.assertTrue(all(row['labels']['under_19'] is None for row in mixed))
        self.assertTrue(all(row['labels']['operator_changed'] is None for row in mixed))
        self.assertTrue(any(row['labels']['operator_changed'] is True for row in records))

    def test_session_gaps_and_visit_times_cannot_change_age_predictors(self):
        first = {**SESSION, 'previous_session_gap_ms': 60000, 'visit_gap_hours': 1,
                 'preferred_hour': 8, 'started_at': '2026-01-01T08:00:00Z'}
        second = {**SESSION, 'previous_session_gap_ms': 864000000, 'visit_gap_hours': 240,
                  'preferred_hour': 23, 'started_at': '2026-08-01T23:00:00Z'}
        self.assertEqual(list(window_records(first, samples(), [labels()])),
                         list(window_records(second, samples(), [labels()])))

    def test_short_session_emits_no_windows(self):
        self.assertEqual(list(window_records(SESSION, samples(100), [labels()])), [])

    def test_export_rejects_same_actor_in_different_splits(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'labels').mkdir()
            (root / 'manifest.json').write_text('{}')
            sessions = [SESSION, {**SESSION, 'session_id': 's2', 'split': 'test'}]
            (root / 'sessions.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in sessions))
            for session in sessions:
                (root / 'labels' / f'{session["session_id"]}.jsonl').write_text(json.dumps(labels()) + '\n')
            with self.assertRaisesRegex(ValueError, 'multiple splits'):
                export_dataset(root)

    def test_export_writes_gzip_split_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'labels').mkdir()
            (root / 'samples').mkdir()
            (root / 'manifest.json').write_text('{"schema_version":1}')
            (root / 'sessions.jsonl').write_text(json.dumps(SESSION) + '\n')
            (root / 'labels/s1.jsonl').write_text(json.dumps(labels()) + '\n')
            with gzip.open(root / 'samples/s1.jsonl.gz', 'wt') as stream:
                stream.write(''.join(json.dumps(row) + '\n' for row in samples()))
            result = export_dataset(root)
            self.assertGreater(result['counts']['train'], 0)
            with gzip.open(root / 'model_windows/train.jsonl.gz', 'rt') as stream:
                first = json.loads(next(stream))
            self.assertEqual(first['account_persona_id'], 'p1')


if __name__ == '__main__':
    unittest.main()
