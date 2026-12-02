import math
import unittest

from modelVF.pre_training.gameplay_features import (
    GAMEPLAY_PAIR_FEATURE_NAMES,
    LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES,
    latest_gameplay_features,
    make_gameplay_features,
    summarize_gameplay,
)


def action(step, **overrides):
    return {
        "step": step,
        "gap_s": 2,
        "bet": 10,
        "balance_before": 100,
        "click_ms": 80,
        "misclick": 0,
        **overrides,
    }


class GameplayFeatureTests(unittest.TestCase):
    def test_summary(self):
        rows = [action(0), action(1, gap_s=8, bet=30, click_ms=120, misclick=1)]
        expected = [math.log(4), 0.2, 100, 0.5, (math.log(11) + math.log(31)) / 2]
        actual_values = summarize_gameplay(rows)
        self.assertEqual(len(actual_values), len(expected))
        for actual, target in zip(actual_values, expected):
            self.assertAlmostEqual(actual, target)

    def test_warmup(self):
        rows = [action(i) for i in range(23)]
        self.assertIsNone(latest_gameplay_features(rows))
        self.assertEqual(make_gameplay_features(rows), [])

    def test_non_overlapping_baseline_and_recent(self):
        rows = [action(i) for i in range(16)]
        rows += [action(i, gap_s=4, bet=20, click_ms=100, misclick=1) for i in range(16, 24)]
        features = latest_gameplay_features(rows)
        expected = [math.log(2), 0.1, 80, 0, math.log(11),
                    math.log(4), 0.2, 100, 1, math.log(21),
                    math.log(2), 0.1, 20, 1, math.log(21) - math.log(11)]
        self.assertEqual(len(features), len(GAMEPLAY_PAIR_FEATURE_NAMES))
        for actual, target in zip(features, expected):
            self.assertAlmostEqual(actual, target)

    def test_historical_and_latest_features_match_without_future_data(self):
        rows = [action(i, click_ms=80 + i) for i in range(28)]
        historical = make_gameplay_features(rows)
        self.assertEqual([step for step, _ in historical], list(range(23, 28)))
        for step, features in historical:
            self.assertEqual(features, latest_gameplay_features(rows[:step + 1]))

    def test_csv_strings_and_labels_ignored(self):
        row = {k: str(v) for k, v in action(0).items()}
        row.update(actor_minor="1", switch_step="0")
        self.assertEqual(summarize_gameplay([row]), summarize_gameplay([action(0)]))

    def test_log_fraction_handles_zero_and_legacy_schema(self):
        self.assertEqual(summarize_gameplay([action(0, bet=0)])[-1], 0)
        rows = [action(i) for i in range(24)]
        old = latest_gameplay_features(rows, include_log_bet_fraction=False)
        current = latest_gameplay_features(rows)
        self.assertEqual(len(old), len(LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES))
        self.assertEqual(old, [value for index, value in enumerate(current) if index % 5 != 4])

    def test_invalid_inputs(self):
        for overrides in (
            {"gap_s": 0}, {"balance_before": 0}, {"bet": 101}, {"bet": -1},
            {"click_ms": -1}, {"click_ms": float("nan")}, {"misclick": 0.5},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                summarize_gameplay([action(0, **overrides)])
        missing = action(0)
        del missing["misclick"]
        with self.assertRaises(ValueError):
            summarize_gameplay([missing])
        with self.assertRaises(ValueError):
            summarize_gameplay([])
        with self.assertRaises(ValueError):
            latest_gameplay_features([], window_size=0)


if __name__ == "__main__":
    unittest.main()
