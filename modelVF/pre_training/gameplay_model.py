"""An independent MLP for gameplay handoff scoring, not age prediction."""

from pathlib import Path

import torch
from torch import nn

from modelVF import configs as cfg
from modelVF.pre_training.gameplay_features import (
    GAMEPLAY_PAIR_FEATURE_NAMES,
    LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES,
    latest_gameplay_features,
)


class GameplayHandoffModel(nn.Module):
    """Score the standardized baseline, recent and difference features."""

    def __init__(self, input_dim=len(GAMEPLAY_PAIR_FEATURE_NAMES)):
        super().__init__()
        self.network = nn.Sequential(
            nn.Linear(input_dim, cfg.GAMEPLAY_HIDDEN_DIM),
            nn.ReLU(),
            nn.Linear(cfg.GAMEPLAY_HIDDEN_DIM, 1),
        )

    def forward(self, features):
        return self.network(features).squeeze(-1)


class GameplayScorer:
    """Load a frozen gameplay checkpoint and score raw vectors or bet records."""

    def __init__(self, model, mean, std, feature_names=GAMEPLAY_PAIR_FEATURE_NAMES):
        self.model = model.eval()
        self.mean = mean
        self.std = std
        self.feature_names = tuple(feature_names)
        if self.feature_names not in (GAMEPLAY_PAIR_FEATURE_NAMES, LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES):
            raise ValueError("Unknown gameplay feature schema")
        self.include_log_bet_fraction = self.feature_names == GAMEPLAY_PAIR_FEATURE_NAMES

    @classmethod
    def from_checkpoint(cls, path=cfg.GAMEPLAY_CHECKPOINT_PATH):
        checkpoint = torch.load(Path(path), map_location="cpu", weights_only=True)
        feature_names = tuple(checkpoint.get("feature_names", ()))
        if (
            checkpoint.get("model_type") != cfg.GAMEPLAY_MODEL_TYPE
            or feature_names not in (GAMEPLAY_PAIR_FEATURE_NAMES, LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES)
            or checkpoint.get("baseline_size") != cfg.GAMEPLAY_BASELINE_SIZE
            or checkpoint.get("window_size") != cfg.GAMEPLAY_WINDOW_SIZE
        ):
            raise ValueError("Incompatible gameplay checkpoint or feature schema")
        mean, std = checkpoint["mean"], checkpoint["std"]
        expected = (len(feature_names),)
        if (mean.shape != expected or std.shape != expected
                or not torch.isfinite(mean).all() or not torch.isfinite(std).all()
                or not (std > 0).all()):
            raise ValueError("Invalid gameplay checkpoint normalization")
        model = GameplayHandoffModel(len(feature_names))
        model.load_state_dict(checkpoint["model_state"])
        return cls(model, mean, std, feature_names)

    @torch.no_grad()
    def score_features(self, features):
        """Return one score for a vector, or a tensor of scores for a batch."""
        values = torch.as_tensor(features, dtype=torch.float32)
        if (values.ndim not in (1, 2) or values.shape[-1] != len(self.feature_names)
                or not torch.isfinite(values).all()):
            raise ValueError("Expected finite gameplay feature vectors")
        return torch.sigmoid(self.model((values - self.mean) / self.std))

    def score_session(self, rows):
        """Score the latest complete gameplay window; None while warming up."""
        features = latest_gameplay_features(rows, include_log_bet_fraction=self.include_log_bet_fraction)
        if features is None:
            return None
        return self.score_features(features).item()
