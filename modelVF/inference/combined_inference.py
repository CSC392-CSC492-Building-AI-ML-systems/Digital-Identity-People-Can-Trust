"""Optional-input inference facade for independently trained model branches.

This module does not change live access-control decisions, update federated
weights, or combine scores into an unvalidated probability. A missing input
produces None, rather than being interpreted as evidence of normal behaviour.
"""

from pathlib import Path

import torch

from modelVF import configs as cfg
from modelVF.pre_training.gameplay_model import GameplayScorer
from modelVF.pre_training.model import KinematicDualModel


class CursorScorer:
    """Stateless scoring of raw cursor window pairs with the existing CNN."""

    def __init__(self, model, mean, std):
        self.model = model.eval()
        self.mean = mean
        self.std = std

    @classmethod
    def from_checkpoint(cls, path=cfg.DEFAULT_CHECKPOINT_PATH):
        checkpoint = torch.load(Path(path), map_location="cpu", weights_only=True)
        if checkpoint.get("model_type") != cfg.MODEL_TYPE_NAME:
            raise ValueError("Incompatible cursor checkpoint")
        model = KinematicDualModel()
        model.load_state_dict(checkpoint["model_state"])
        return cls(model, checkpoint["mean"], checkpoint["std"])

    @torch.no_grad()
    def score_pair(self, baseline, current):
        """Return (minor score, handoff score) for one pair or a batch."""
        baseline = torch.as_tensor(baseline, dtype=torch.float32)
        current = torch.as_tensor(current, dtype=torch.float32)
        if (
            baseline.ndim not in (2, 3)
            or baseline.shape != current.shape
            or baseline.shape[-2:] != (cfg.WINDOW_SIZE, cfg.IN_CHANNELS)
            or not torch.isfinite(baseline).all()
            or not torch.isfinite(current).all()
        ):
            raise ValueError("Expected matching finite cursor window pairs")
        minor, handoff = self.model(
            (baseline - self.mean) / self.std,
            (current - self.mean) / self.std,
        )
        if baseline.ndim == 2:
            return minor.sigmoid().squeeze(0), handoff.sigmoid().squeeze(0)
        return minor.sigmoid(), handoff.sigmoid()


class CombinedScorer:
    """Expose both independent branches through one prediction interface."""

    def __init__(self, cursor=None, gameplay=None):
        if cursor is None and gameplay is None:
            raise ValueError("At least one trained branch must be configured")
        self.cursor = cursor
        self.gameplay = gameplay

    @classmethod
    def from_checkpoints(cls, cursor_path=None, gameplay_path=None):
        cursor = CursorScorer.from_checkpoint(cursor_path) if cursor_path is not None else None
        gameplay = GameplayScorer.from_checkpoint(gameplay_path) if gameplay_path is not None else None
        return cls(cursor=cursor, gameplay=gameplay)

    def predict(self, *, cursor_pair=None, gameplay_features=None, gameplay_rows=None):
        """Score either or both modalities; never substitute or fuse scores.

        ``cursor_pair`` is a raw (baseline, current) pair of kinematic windows.
        ``gameplay_features`` is a raw vector (or batch) matching the gameplay
        checkpoint's feature schema (15 for the current model). Alternatively,
        pass ``gameplay_rows`` for a single session and let the scorer extract
        its latest window. Scores are tensors for vector inputs, floats for
        gameplay rows, or None when a modality is unavailable or warming up.
        """
        if gameplay_features is not None and gameplay_rows is not None:
            raise ValueError("Provide gameplay features or gameplay rows, not both")

        result = {
            "minor_score": None,
            "cursor_handoff_score": None,
            "gameplay_handoff_score": None,
        }
        if cursor_pair is not None:
            if self.cursor is None:
                raise ValueError("No cursor model configured")
            result["minor_score"], result["cursor_handoff_score"] = self.cursor.score_pair(*cursor_pair)
        if gameplay_features is not None or gameplay_rows is not None:
            if self.gameplay is None:
                raise ValueError("No gameplay model configured")
            if gameplay_features is not None:
                result["gameplay_handoff_score"] = self.gameplay.score_features(gameplay_features)
            else:
                result["gameplay_handoff_score"] = self.gameplay.score_session(gameplay_rows)
        return result
