import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import torch

from modelVF import configs as cfg
from modelVF.inference.combined_inference import CombinedScorer, CursorScorer
from modelVF.pre_training.gameplay_dataset import handoff_step, make_gameplay_examples, make_gameplay_loaders
from modelVF.pre_training.gameplay_features import (
    GAMEPLAY_PAIR_FEATURE_NAMES, LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES, latest_gameplay_features,
)
from modelVF.pre_training.gameplay_model import GameplayHandoffModel, GameplayScorer
from modelVF.pre_training.model import KinematicDualModel


def action(step):
    return {"step": step, "gap_s": 2, "bet": 10, "balance_before": 100,
            "click_ms": 80, "misclick": 0, "switch_step": 24}


class CombinedInferenceTests(unittest.TestCase):
    def setUp(self):
        self.cursor = CursorScorer(KinematicDualModel(), torch.zeros(5), torch.ones(5))
        feature_dim = len(GAMEPLAY_PAIR_FEATURE_NAMES)
        self.gameplay = GameplayScorer(GameplayHandoffModel(), torch.zeros(feature_dim), torch.ones(feature_dim))
        self.combined = CombinedScorer(self.cursor, self.gameplay)
        self.base = torch.randn(cfg.WINDOW_SIZE, cfg.IN_CHANNELS)
        self.current = torch.randn_like(self.base)
        self.features = torch.randn(feature_dim)

    def test_cursor_only_matches_existing_cnn(self):
        result = self.combined.predict(cursor_pair=(self.base, self.current))
        with torch.no_grad():
            minor, handoff = self.cursor.model(self.base, self.current)
        torch.testing.assert_close(result["minor_score"], minor.sigmoid().squeeze(0))
        torch.testing.assert_close(result["cursor_handoff_score"], handoff.sigmoid().squeeze(0))
        self.assertIsNone(result["gameplay_handoff_score"])

    def test_gameplay_only_matches_independent_scorer(self):
        result = self.combined.predict(gameplay_features=self.features)
        torch.testing.assert_close(result["gameplay_handoff_score"], self.gameplay.score_features(self.features))
        self.assertIsNone(result["minor_score"])
        self.assertIsNone(result["cursor_handoff_score"])

    def test_both_modalities_preserve_separate_predictions(self):
        result = self.combined.predict(cursor_pair=(self.base, self.current), gameplay_features=self.features)
        for branch in (self.combined.predict(cursor_pair=(self.base, self.current)),
                       self.combined.predict(gameplay_features=self.features)):
            for key, score in branch.items():
                if score is not None:
                    torch.testing.assert_close(result[key], score, rtol=0, atol=0)

    def test_batches_and_warmup(self):
        result = self.combined.predict(cursor_pair=(self.base.repeat(3, 1, 1), self.current.repeat(3, 1, 1)),
                                       gameplay_features=self.features.repeat(3, 1))
        self.assertTrue(all(score.shape == (3,) for score in result.values()))
        self.assertIsNone(self.combined.predict(gameplay_rows=[action(0)])["gameplay_handoff_score"])
        self.assertEqual(self.combined.predict(), {"minor_score": None, "cursor_handoff_score": None,
                                                  "gameplay_handoff_score": None})

    def test_invalid_or_unconfigured_modalities(self):
        with self.assertRaises(ValueError):
            self.combined.predict(gameplay_features=self.features, gameplay_rows=[])
        with self.assertRaises(ValueError):
            CombinedScorer(cursor=self.cursor).predict(gameplay_features=self.features)
        with self.assertRaises(ValueError):
            self.combined.predict(cursor_pair=(self.base[:-1], self.current))
        with self.assertRaises(ValueError):
            self.combined.predict(gameplay_features=torch.zeros(18))

    def test_gameplay_checkpoint_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gameplay.pt"
            checkpoint = {
                "model_type": cfg.GAMEPLAY_MODEL_TYPE,
                "model_state": self.gameplay.model.state_dict(),
                "mean": self.gameplay.mean, "std": self.gameplay.std,
                "feature_names": list(GAMEPLAY_PAIR_FEATURE_NAMES),
                "baseline_size": cfg.GAMEPLAY_BASELINE_SIZE,
                "window_size": cfg.GAMEPLAY_WINDOW_SIZE,
            }
            torch.save(checkpoint, path)
            restored = CombinedScorer.from_checkpoints(gameplay_path=path)
            torch.testing.assert_close(restored.predict(gameplay_features=self.features)["gameplay_handoff_score"],
                                       self.gameplay.score_features(self.features), rtol=0, atol=0)
            checkpoint["feature_names"] = list(reversed(GAMEPLAY_PAIR_FEATURE_NAMES))
            torch.save(checkpoint, path)
            with self.assertRaises(ValueError):
                GameplayScorer.from_checkpoint(path)

    def test_gameplay_labels_only_change_at_handoff(self):
        rows = [action(step) for step in range(26)]
        self.assertEqual(handoff_step(rows), 24)
        features, labels = make_gameplay_examples([rows])
        self.assertEqual(features.shape, (3, len(GAMEPLAY_PAIR_FEATURE_NAMES)))
        self.assertEqual(labels.tolist(), [0., 1., 1.])

    def test_legacy_gameplay_checkpoint_and_row_scoring(self):
        names = LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES
        model = GameplayHandoffModel(len(names))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.pt"
            torch.save({
                "model_type": cfg.GAMEPLAY_MODEL_TYPE, "model_state": model.state_dict(),
                "mean": torch.zeros(len(names)), "std": torch.ones(len(names)),
                "feature_names": list(names), "baseline_size": cfg.GAMEPLAY_BASELINE_SIZE,
                "window_size": cfg.GAMEPLAY_WINDOW_SIZE,
            }, path)
            legacy = GameplayScorer.from_checkpoint(path)
            self.assertFalse(legacy.include_log_bet_fraction)
            rows = [action(step) for step in range(24)]
            expected = legacy.score_features(latest_gameplay_features(rows, include_log_bet_fraction=False)).item()
            self.assertEqual(legacy.score_session(rows), expected)

    def test_extra_sessions_only_in_training_loader(self):
        original_splits = [[[action(step) for step in range(24)]] for _ in range(3)]
        extra = [[dict(action(step), bet=20) for step in range(24)]]
        with patch("modelVF.pre_training.gameplay_dataset.get_gameplay_session_splits", return_value=original_splits):
            train, val, test, _, _ = make_gameplay_loaders(extra_train_sessions=extra)
        self.assertEqual([len(loader.dataset) for loader in (train, val, test)], [2, 1, 1])


if __name__ == "__main__":
    unittest.main()
