"""Load and split the original synthetic bet records for the gameplay MLP."""

import csv
from pathlib import Path
import random

import torch
from torch.utils.data import DataLoader, TensorDataset

from modelVF import configs as cfg
from modelVF.pre_training.gameplay_features import make_gameplay_features


def load_gameplay_sessions(path):
    """Group actions by session ID, in the original numeric session/step order."""
    grouped = {}
    with Path(path).open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            grouped.setdefault(int(row["session_id"]), []).append(row)

    return [
        sorted(grouped[session_id], key=lambda row: int(row["step"]))
        for session_id in sorted(grouped)
    ]


def get_gameplay_session_splits(data_dir=cfg.GAMEPLAY_DATA_DIR, seed=cfg.DEFAULT_SEED):
    """Reproduce the original model's stratified 70/15/15 session split."""
    data_dir = Path(data_dir)
    rng = random.Random(seed)
    splits = [[], [], []]
    for filename in ("sessions.csv", "handoff_sessions.csv"):
        sessions = load_gameplay_sessions(data_dir / filename)
        rng.shuffle(sessions)
        train_end = int(len(sessions) * cfg.TRAIN_SPLIT_RATIO)
        val_end = int(len(sessions) * cfg.VAL_SPLIT_RATIO)
        for split, portion in zip(splits, (
            sessions[:train_end], sessions[train_end:val_end], sessions[val_end:],
        )):
            split.extend(portion)
    return splits


def handoff_step(rows):
    """Read a session's synthetic handoff label, if it has one."""
    value = rows[0].get("switch_step")
    return int(value) if value not in (None, "") else None


def make_gameplay_examples(sessions, *, include_log_bet_fraction=True):
    """Return tensors of gameplay inputs and handoff labels for a split."""
    features, labels = [], []
    for rows in sessions:
        switch = handoff_step(rows)
        for step, vector in make_gameplay_features(rows, include_log_bet_fraction=include_log_bet_fraction):
            features.append(vector)
            labels.append(float(switch is not None and step >= switch))
    if not features:
        raise ValueError("No complete gameplay feature windows in split")
    return torch.tensor(features, dtype=torch.float32), torch.tensor(labels, dtype=torch.float32)


def make_gameplay_loaders(data_dir=cfg.GAMEPLAY_DATA_DIR, batch_size=cfg.GAMEPLAY_BATCH_SIZE,
                          seed=cfg.DEFAULT_SEED, *, include_log_bet_fraction=True,
                          extra_train_sessions=None):
    """Build data loaders using normalization fitted only on training data."""
    session_splits = get_gameplay_session_splits(data_dir, seed)
    if extra_train_sessions is not None:
        session_splits[0].extend(extra_train_sessions)
    splits = [make_gameplay_examples(split_rows, include_log_bet_fraction=include_log_bet_fraction)
              for split_rows in session_splits]
    train_x = splits[0][0]
    mean = train_x.mean(dim=0)
    std = train_x.std(dim=0, unbiased=False)
    std = torch.where(std == 0, torch.ones_like(std), std)
    loaders = [
        DataLoader(TensorDataset((x - mean) / std, y), batch_size=batch_size,
                   shuffle=(index == 0))
        for index, (x, y) in enumerate(splits)
    ]
    return (*loaders, mean, std)
