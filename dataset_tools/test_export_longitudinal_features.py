"""Chronological enrollment and actual session-boundary pairing checks."""

import gzip
import json
from pathlib import Path
import tempfile
import unittest

from dataset_tools.export_longitudinal_features import export_longitudinal_dataset


def operator(actor='account', changed=False, time=0, under=False):
    return {'event': 'operator_start', 't_ms': time, 'actor_persona_id': actor,
            'operator_changed': changed, 'under_19': under}


class Fixture:
    def __init__(self, directory):
        self.root = Path(directory)
        (self.root / 'labels').mkdir()
        (self.root / 'samples').mkdir()
        (self.root / 'manifest.json').write_text('{"schema_version":3,"complete":true}')
        self.sessions = []

    def visit(self, index, labels=None, baseline=None, account='account', split='train',
              end=6000, start=None, boundary_changed=None):
        session_id = f'{account}_session_{index:02d}'
        session = {'session_id': session_id, 'account_persona_id': account,
                   'visit_index': index, 'baseline': index <= 3 if baseline is None else baseline,
                   'split': split, 'viewport': {'width': 1920, 'height': 1080},
                   'duration_ms': end, 'start_ms': index * 100000 if start is None else start}
        if boundary_changed is not None:
            session['boundary_operator_changed'] = boundary_changed
        self.sessions.append(session)
        labels = [operator(account)] if labels is None else labels
        (self.root / 'labels' / f'{session_id}.jsonl').write_text(
            ''.join(json.dumps(label) + '\n' for label in labels))
        with gzip.open(self.root / 'samples' / f'{session_id}.jsonl.gz', 'wt') as stream:
            for time in range(0, end + 1, 20):
                stream.write(json.dumps({'event': 'sample', 't_ms': time,
                                         'x': 10 + time / 20, 'y': 30 + time / 40}) + '\n')
        return session

    def save(self):
        (self.root / 'sessions.jsonl').write_text(
            ''.join(json.dumps(session) + '\n' for session in self.sessions))

    def records(self, folder='model_pairs', split='train'):
        with gzip.open(self.root / folder / f'{split}.jsonl.gz', 'rt') as stream:
            return [json.loads(line) for line in stream]


class LongitudinalExportTest(unittest.TestCase):
    def test_session_start_replacement_label_and_earlier_enrollment_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            for visit in (1, 2, 3):
                fixture.visit(visit)
            fixture.visit(4, [operator('replacement', True, under=True)], boundary_changed=True)
            fixture.save()
            result = export_longitudinal_dataset(directory)
            rows = fixture.records()
            self.assertTrue(rows)
            self.assertTrue(all(row['session_id'] == 'account_session_04' for row in rows))
            self.assertEqual({row['baseline_session_id'] for row in rows},
                             {f'account_session_{index:02d}' for index in (1, 2, 3)})
            self.assertTrue(all(row['labels'] == {'under_19': True, 'operator_changed': True} for row in rows))
            self.assertEqual(len(rows[0]['features']), 16)
            self.assertEqual(len(rows[0]['features'][0]), 5)
            self.assertEqual(result['enrollment_visits_used'], 3)
            self.assertNotIn('previous_session_gap_ms', rows[0])
            self.assertEqual(result['counts']['validation'], 0)

    def test_return_to_holder_is_boundary_change_but_not_account_anomaly(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            for visit in (1, 2, 3):
                fixture.visit(visit)
            fixture.visit(4, [operator('replacement', True, under=True)], boundary_changed=True)
            fixture.visit(5, boundary_changed=True)
            fixture.save()
            export_longitudinal_dataset(directory)
            pairs = [row for row in fixture.records() if row['session_id'] == 'account_session_05']
            boundaries = [row for row in fixture.records('boundary_pairs') if row['session_id'] == 'account_session_05']
            self.assertTrue(pairs)
            self.assertTrue(all(row['labels']['operator_changed'] is False for row in pairs))
            self.assertEqual(len(boundaries), 1)
            self.assertEqual(boundaries[0]['baseline_session_id'], 'account_session_04')
            self.assertTrue(boundaries[0]['labels']['operator_changed'])
            self.assertFalse(boundaries[0]['labels']['under_19'])

    def test_contaminated_enrollment_is_excluded_and_missing_baseline_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            fixture.visit(1, [operator('replacement', True)])
            fixture.visit(2, end=100)
            fixture.visit(3, baseline=False)
            fixture.visit(4)
            fixture.save()
            result = export_longitudinal_dataset(directory)
            self.assertEqual(fixture.records(), [])
            self.assertEqual(result['enrollment_windows_per_account']['account'], 0)
            self.assertEqual({row['reason'] for row in result['skipped_enrollment']},
                             {'not_account_holder_only', 'no_full_enrollment_window', 'not_marked_baseline'})
            self.assertIn({'session_id': 'account_session_04', 'reason': 'no_earlier_account_holder_baseline'},
                          result['skipped_sessions'])

    def test_mid_session_transition_windows_are_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            for visit in (1, 2, 3):
                fixture.visit(visit)
            fixture.visit(4, [operator(), operator('replacement', True, time=3000, under=True)])
            fixture.save()
            result = export_longitudinal_dataset(directory)
            self.assertGreater(result['mixed_windows_skipped'], 0)
            rows = fixture.records()
            self.assertTrue(any(row['labels']['operator_changed'] for row in rows))
            self.assertTrue(any(not row['labels']['operator_changed'] for row in rows))
            self.assertTrue(all(not (row['start_ms'] < 3000 <= row['end_ms']) for row in rows))
            boundary = [row for row in fixture.records('boundary_pairs') if row['session_id'] == 'account_session_04'][0]
            self.assertFalse(boundary['labels']['operator_changed'])
            self.assertLess(boundary['end_ms'], 3000)

    def test_session_gaps_and_calendar_times_cannot_change_predictors(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            for visit in (1, 2, 3, 4):
                fixture.visit(visit)
            fixture.save()
            export_longitudinal_dataset(directory)
            original = fixture.records()
            for visit in fixture.sessions:
                visit['start_ms'] += 100000000
                visit['previous_session_gap_ms'] = 8640000000
                visit['preferred_hour'] = 23
                visit['started_at'] = '2030-01-01T23:00:00Z'
            fixture.save()
            export_longitudinal_dataset(directory)
            self.assertEqual(original, fixture.records())

    def test_split_leakage_is_rejected_even_for_replacement_actor(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            fixture.visit(1)
            fixture.visit(1, [operator('account', True)], account='other', split='test')
            fixture.save()
            with self.assertRaisesRegex(ValueError, 'multiple splits'):
                export_longitudinal_dataset(directory)

    def test_future_dated_enrollment_cannot_supply_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            for visit in (1, 2, 3):
                fixture.visit(visit, start=1000000 + visit * 100000)
            fixture.visit(4, start=400000)
            fixture.save()
            result = export_longitudinal_dataset(directory)
            self.assertEqual(fixture.records(), [])
            self.assertIn({'session_id': 'account_session_04', 'reason': 'no_earlier_account_holder_baseline'},
                          result['skipped_sessions'])

    def test_mismatched_boundary_metadata_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            fixture.visit(1)
            fixture.visit(2, boundary_changed=True)
            fixture.save()
            with self.assertRaisesRegex(ValueError, 'boundary_operator_changed'):
                export_longitudinal_dataset(directory)

    def test_incomplete_capture_is_not_exported_as_training_data(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            (fixture.root / 'manifest.json').write_text('{"complete":false}')
            with self.assertRaisesRegex(ValueError, 'Finish dataset'):
                export_longitudinal_dataset(directory)


if __name__ == '__main__':
    unittest.main()
