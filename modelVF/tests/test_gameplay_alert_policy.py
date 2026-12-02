import unittest

from modelVF.inference.gameplay_alert_policy import GameplayAlertPolicy
from modelVF.pre_training.evaluate_gameplay import summarize_alerts


class GameplayAlertPolicyTests(unittest.TestCase):
    def test_three_consecutive_windows(self):
        policy = GameplayAlertPolicy(0.55, 3)
        results = [policy.observe(step, score) for step, score in enumerate((0.9, 0.2, 0.8, 0.7, 0.55, 0.1, 0.9))]
        self.assertEqual(results, [False, False, False, False, True, False, False])

    def test_missing_and_skipped_windows_reset_streak(self):
        policy = GameplayAlertPolicy(0.55, 2)
        self.assertFalse(policy.observe(23, 0.8))
        self.assertFalse(policy.observe(24, None))
        self.assertFalse(policy.observe(25, 0.8))
        self.assertFalse(policy.observe(27, 0.8))
        self.assertTrue(policy.observe(28, 0.8))

    def test_duplicate_steps_are_rejected(self):
        policy = GameplayAlertPolicy()
        policy.observe(23, 0.8)
        with self.assertRaises(ValueError):
            policy.observe(23, 0.8)

    def test_normal_and_handoff_session_metrics(self):
        scored = [
            ((23, 24, 25, 26), (0.9, 0.1, 0.9, 0.1), None),
            ((23, 24, 25, 26, 27), (0.1, 0.6, 0.8, 0.7, 0.9), 24),
            ((23, 24, 25, 26, 27), (0.9, 0.9, 0.9, 0.1, 0.1), 27),
        ]
        stats = summarize_alerts(scored, 0.55, 3)
        self.assertEqual(stats['normal_alerts'], 0)
        self.assertEqual(stats['detected'], 1)
        self.assertEqual(stats['pre_alerts'], 1)
        self.assertEqual(stats['mean_delay'], 2)
        self.assertEqual(summarize_alerts(scored, 0.55, 1)['normal_alerts'], 1)

    def test_invalid_configuration_and_scores(self):
        for threshold, windows in ((-0.1, 3), (float('nan'), 3), (0.55, 0), (0.55, 1.5)):
            with self.subTest(threshold=threshold, windows=windows), self.assertRaises(ValueError):
                GameplayAlertPolicy(threshold, windows)
        with self.assertRaises(ValueError):
            GameplayAlertPolicy().observe(23, float('nan'))


if __name__ == '__main__':
    unittest.main()
