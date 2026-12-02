"""Load Ghost-cursor Mines ``model_windows`` into Dual-Head training DataLoaders.

Windows come from ``dataset_tools/export_features.py`` and already use the same
5 kinematic channels and window length as live ``modelVF`` inference. Each
session's earliest usable window acts as the baseline; later windows are the
current view — matching how the live engine compares against a session baseline.
Mixed-operator transition windows are dropped (null binary labels).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import gzip
import json
import sys

import numpy as np
import torch
from torch.utils.data import DataLoader, TensorDataset

_MODEL_VF_DIR = str(Path(__file__).resolve().parents[1])
_PRE_TRAIN_DIR = str(Path(__file__).resolve().parent)
for _p in (_MODEL_VF_DIR, _PRE_TRAIN_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import configs as cfg


def _write_mines_dataset_log(lines):
    """Write Mines dataset summary lines to the dedicated step-3 log."""
    log_path = cfg.MINES_DATASET_LOG_PATH
    log_path.parent.mkdir(parents=True, exist_ok=True)
    ts_str = datetime.now(timezone.utc).isoformat()
    formatted = [f"[{ts_str}] {line}" for line in lines]
    with open(log_path, "w", encoding="utf-8") as f:
        f.write("\n".join(formatted) + "\n")
    for line in formatted:
        print(line, flush=True)
    return log_path


def _read_jsonl(path: Path):
    opener = gzip.open if path.suffix == ".gz" or path.name.endswith(".jsonl.gz") else open
    with opener(path, "rt", encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{number}: invalid JSON") from exc


def _window_usable(row: dict) -> bool:
    labels = row.get("labels") or {}
    if labels.get("mixed_operator") is True:
        return False
    if labels.get("under_19") is None or labels.get("operator_changed") is None:
        return False
    features = row.get("features")
    if not isinstance(features, list) or len(features) != cfg.WINDOW_SIZE:
        return False
    if any(len(step) != cfg.IN_CHANNELS for step in features):
        return False
    return True


def load_mines_windows(split: str, windows_dir: Path | str = cfg.DEFAULT_MINES_WINDOWS_DIR):
    """Load one split's usable Mines windows (mixed/null labels excluded)."""
    windows_dir = Path(windows_dir)
    filename = cfg.MINES_SPLIT_FILES.get(split)
    if filename is None:
        raise ValueError(f"Unknown Mines split: {split!r}")
    path = windows_dir / filename
    if not path.is_file():
        raise FileNotFoundError(
            f"Missing Mines windows file: {path}. Run dataset_tools/export_features.py first."
        )
    rows = [row for row in _read_jsonl(path) if _window_usable(row)]
    return rows


def _scenario_name(under_19: bool, operator_changed: bool) -> str:
    if operator_changed and under_19:
        return "adult_to_minor_handoff"
    if operator_changed and not under_19:
        return "adult_to_adult_handoff"
    if under_19:
        return "child_starts"
    return "normal_adult"


def build_mines_pairs(rows: list[dict]):
    """Build ``(base, curr, y_minor, y_handoff, meta)`` pairs within each session.

    The first usable window is the baseline (also trained against itself so the
    minor head sees session starts). Later windows keep that same baseline.
    """
    by_session: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_session[str(row.get("session_id") or row.get("account_persona_id"))].append(row)

    examples = []
    counts = defaultdict(int)
    for session_id, session_rows in by_session.items():
        session_rows.sort(key=lambda row: float(row.get("start_ms", 0.0)))
        baseline = None
        for row in session_rows:
            features = np.asarray(row["features"], dtype=np.float32)
            labels = row["labels"]
            under_19 = bool(labels["under_19"])
            operator_changed = bool(labels["operator_changed"])
            scenario = _scenario_name(under_19, operator_changed)
            meta = {
                "scenario": scenario,
                "session_id": session_id,
                "under_19": under_19,
                "operator_changed": operator_changed,
                "is_senior": False,
            }

            if baseline is None:
                baseline = features
                # Session start: no handoff yet; still supervise the minor head.
                examples.append(
                    (
                        baseline,
                        features,
                        float(under_19),
                        0.0,
                        {**meta, "scenario": "child_starts" if under_19 else "normal_adult"},
                    )
                )
                counts[examples[-1][4]["scenario"]] += 1
                continue

            examples.append(
                (
                    baseline,
                    features,
                    float(under_19),
                    float(operator_changed),
                    meta,
                )
            )
            counts[scenario] += 1

    return examples, dict(counts)


def _examples_to_tensors(examples):
    if not examples:
        empty = torch.zeros((0, cfg.WINDOW_SIZE, cfg.IN_CHANNELS), dtype=torch.float32)
        zeros = torch.zeros((0,), dtype=torch.float32)
        return empty, empty, zeros, zeros
    base_arr = np.stack([ex[0] for ex in examples]).astype(np.float32)
    curr_arr = np.stack([ex[1] for ex in examples]).astype(np.float32)
    y_minor = np.asarray([ex[2] for ex in examples], dtype=np.float32)
    y_handoff = np.asarray([ex[3] for ex in examples], dtype=np.float32)
    return (
        torch.from_numpy(base_arr),
        torch.from_numpy(curr_arr),
        torch.from_numpy(y_minor),
        torch.from_numpy(y_handoff),
    )


def make_mines_loaders(
    windows_dir: Path | str = cfg.DEFAULT_MINES_WINDOWS_DIR,
    batch_size: int = cfg.DEFAULT_BATCH_SIZE,
    write_log: bool = True,
):
    """Build normalized train/val/test loaders from Mines ``model_windows``.

    :return: ``(train_loader, val_loader, test_loader, mean, std, pair_lists)``
        where ``pair_lists`` is a dict of raw pairs keyed by split (for eval).
    """
    windows_dir = Path(windows_dir)
    split_rows = {
        "train": load_mines_windows("train", windows_dir),
        "validation": load_mines_windows("validation", windows_dir),
        "test": load_mines_windows("test", windows_dir),
    }

    pair_lists = {}
    count_summaries = {}
    tensor_splits = []
    for split_name in ("train", "validation", "test"):
        pairs, counts = build_mines_pairs(split_rows[split_name])
        if split_name == "train" and not pairs:
            raise RuntimeError(
                f"No usable Mines training pairs under {windows_dir}. "
                "Check export_features output and label fields."
            )
        pair_lists[split_name] = pairs
        count_summaries[split_name] = counts
        tensor_splits.append(_examples_to_tensors(pairs))

    train_base, train_curr, _, _ = tensor_splits[0]
    combined = torch.cat([train_base, train_curr], dim=0)
    mean = combined.mean(dim=(0, 1))
    std = combined.std(dim=(0, 1), unbiased=False)
    std = torch.where(std == 0, torch.ones_like(std), std)

    loaders = []
    for idx, (base_t, curr_t, ym_t, yh_t) in enumerate(tensor_splits):
        base_norm = (base_t - mean) / std
        curr_norm = (curr_t - mean) / std
        dataset = TensorDataset(base_norm, curr_norm, ym_t, yh_t)
        loaders.append(DataLoader(dataset, batch_size=batch_size, shuffle=(idx == 0)))

    if write_log:
        _write_mines_dataset_log(
            [
                "STEP 3 SUMMARY (Mines): Dataset Splits & Standardization",
                f"Windows dir: {windows_dir}",
                f"Raw usable windows -> train: {len(split_rows['train'])}, "
                f"val: {len(split_rows['validation'])}, test: {len(split_rows['test'])}",
                f"Paired samples -> train: {len(pair_lists['train'])}, "
                f"val: {len(pair_lists['validation'])}, test: {len(pair_lists['test'])}",
                f"Train scenario counts: {count_summaries['train']}",
                f"Batch size: {batch_size}",
                f"Training channel mean: {[round(float(v), 6) for v in mean.tolist()]}",
                f"Training channel std:  {[round(float(v), 6) for v in std.tolist()]}",
            ]
        )

    return (*loaders, mean, std, pair_lists)
