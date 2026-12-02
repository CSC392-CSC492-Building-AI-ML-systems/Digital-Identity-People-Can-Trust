"""Evaluate a trained Dual-Head 1D-CNN checkpoint and log scenario metrics.

Supports TACD scenario alert rates and Mines windows with System Card-style
metrics (precision, recall, F1, false-positive / false-negative rates).
"""

from datetime import datetime, timezone
from pathlib import Path
import argparse
import sys
import torch

_MODEL_VF_DIR = str(Path(__file__).resolve().parents[1])
_PRE_TRAIN_DIR = str(Path(__file__).resolve().parent)
for _p in (_MODEL_VF_DIR, _PRE_TRAIN_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import configs as cfg
from dataset import get_session_splits
from augment_minors import build_training_pairs
from mines_dataset import make_mines_loaders
from model import KinematicDualModel


def _write_eval_log(lines, log_path=None):
    """Write evaluation summary lines to disk and print to stdout.

    :param lines: Summary lines to write.
    :type lines: list[str]
    :param log_path: Optional override log path (Mines vs TACD).
    :type log_path: Path or None
    :return: Path to the written log file.
    :rtype: Path
    """
    path = log_path or (cfg.PRETRAINING_LOGS_DIR / cfg.EVALUATE_LOG_FILENAME)
    path.parent.mkdir(parents=True, exist_ok=True)
    ts_str = datetime.now(timezone.utc).isoformat()
    formatted = [f"[{ts_str}] {line}" for line in lines]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(formatted) + "\n")
    for line in formatted:
        print(line, flush=True)
    return path


def _binary_rates(y_true, y_pred):
    """Return precision, recall, F1, FPR, FNR for boolean lists."""
    tp = fp = tn = fn = 0
    for truth, pred in zip(y_true, y_pred):
        if truth and pred:
            tp += 1
        elif not truth and pred:
            fp += 1
        elif not truth and not pred:
            tn += 1
        else:
            fn += 1
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    fnr = fn / (fn + tp) if (fn + tp) else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "fpr": fpr,
        "fnr": fnr,
        "support": tp + fp + tn + fn,
    }


def _format_rates(name, rates):
    return (
        f"  {name}: n={rates['support']} | "
        f"P={rates['precision']:.3f} R={rates['recall']:.3f} F1={rates['f1']:.3f} | "
        f"FPR={rates['fpr']:.3f} FNR={rates['fnr']:.3f} | "
        f"TP={rates['tp']} FP={rates['fp']} TN={rates['tn']} FN={rates['fn']}"
    )


def evaluate_tacd_checkpoint(checkpoint_path, tacd_dir, seed, split_name, threshold):
    """Original TACD scenario alert-rate evaluation."""
    ckpt = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    model = KinematicDualModel()
    model.load_state_dict(ckpt["model_state"])
    model.eval()

    mean = ckpt["mean"]
    std = ckpt["std"]
    split_idx = 1 if split_name == "validation" else 2
    sessions = get_session_splits(tacd_dir=tacd_dir, seed=seed)[split_idx]
    examples = build_training_pairs(sessions, seed=seed + split_idx, write_log=False)

    stats = {
        "normal_adult": [0, 0],
        "senior_adult": [0, 0],
        "child_starts": [0, 0],
        "adult_to_minor_handoff": [0, 0],
        "adult_to_adult_handoff": [0, 0],
    }

    with torch.no_grad():
        for base_w, curr_w, _, _, meta in examples:
            b_t = (torch.tensor(base_w, dtype=torch.float32) - mean) / std
            c_t = (torch.tensor(curr_w, dtype=torch.float32) - mean) / std
            logit_m, logit_h = model(b_t.unsqueeze(0), c_t.unsqueeze(0))
            prob_m = torch.sigmoid(logit_m).item()
            prob_h = torch.sigmoid(logit_h).item()
            flagged = (prob_m >= threshold) or (prob_h >= threshold)

            scen = meta["scenario"]
            stats[scen][0] += 1
            stats[scen][1] += int(flagged)

            if scen == "normal_adult" and meta["is_senior"]:
                stats["senior_adult"][0] += 1
                stats["senior_adult"][1] += int(flagged)

    summary_lines = [
        "STEP 5 SUMMARY: Checkpoint Evaluation (TACD)",
        f"Checkpoint: {checkpoint_path} | Split: {split_name} | Threshold: {threshold}",
    ]
    for key, (total, alerts) in stats.items():
        pct = (alerts / total * 100.0) if total else 0.0
        summary_lines.append(f"  {key:26s}: {alerts:4d}/{total:4d} ({pct:5.1f}%)")

    _write_eval_log(summary_lines)
    return summary_lines


def evaluate_mines_checkpoint(checkpoint_path, windows_dir, split_name, threshold):
    """Evaluate Mines pairs with F1 / FPR / FNR for minor, handoff, and combined flag."""
    ckpt = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    model = KinematicDualModel()
    model.load_state_dict(ckpt["model_state"])
    model.eval()

    mean = ckpt["mean"]
    std = ckpt["std"]
    _, _, _, loaded_mean, loaded_std, pair_lists = make_mines_loaders(
        windows_dir=windows_dir,
        batch_size=cfg.DEFAULT_BATCH_SIZE,
        write_log=False,
    )
    # Prefer checkpoint normalization (what the model was trained with)
    del loaded_mean, loaded_std
    examples = pair_lists[split_name if split_name != "validation" else "validation"]

    y_minor_true = []
    y_minor_pred = []
    y_handoff_true = []
    y_handoff_pred = []
    y_flag_true = []
    y_flag_pred = []
    scenario_stats = {
        "normal_adult": [0, 0],
        "child_starts": [0, 0],
        "adult_to_minor_handoff": [0, 0],
        "adult_to_adult_handoff": [0, 0],
    }

    with torch.no_grad():
        for base_w, curr_w, y_minor, y_handoff, meta in examples:
            b_t = (torch.tensor(base_w, dtype=torch.float32) - mean) / std
            c_t = (torch.tensor(curr_w, dtype=torch.float32) - mean) / std
            logit_m, logit_h = model(b_t.unsqueeze(0), c_t.unsqueeze(0))
            prob_m = torch.sigmoid(logit_m).item()
            prob_h = torch.sigmoid(logit_h).item()
            pred_m = prob_m >= threshold
            pred_h = prob_h >= threshold
            flagged = pred_m or pred_h

            truth_m = bool(y_minor)
            truth_h = bool(y_handoff)
            should_flag = truth_m or truth_h

            y_minor_true.append(truth_m)
            y_minor_pred.append(pred_m)
            y_handoff_true.append(truth_h)
            y_handoff_pred.append(pred_h)
            y_flag_true.append(should_flag)
            y_flag_pred.append(flagged)

            scen = meta["scenario"]
            if scen in scenario_stats:
                scenario_stats[scen][0] += 1
                scenario_stats[scen][1] += int(flagged)

    minor_rates = _binary_rates(y_minor_true, y_minor_pred)
    handoff_rates = _binary_rates(y_handoff_true, y_handoff_pred)
    flag_rates = _binary_rates(y_flag_true, y_flag_pred)

    summary_lines = [
        "STEP 5 SUMMARY: Checkpoint Evaluation (Mines)",
        f"Checkpoint: {checkpoint_path} | Split: {split_name} | Threshold: {threshold}",
        f"Windows dir: {windows_dir}",
        _format_rates("minor_head", minor_rates),
        _format_rates("handoff_head", handoff_rates),
        _format_rates("combined_flag", flag_rates),
        "Scenario alert rates (flagged / total):",
    ]
    for key, (total, alerts) in scenario_stats.items():
        pct = (alerts / total * 100.0) if total else 0.0
        summary_lines.append(f"  {key:26s}: {alerts:4d}/{total:4d} ({pct:5.1f}%)")

    # System Card targets called out explicitly for the presentation story
    summary_lines.append(
        f"System-card style adult FPR (combined on non-risk windows): "
        f"{_adult_fpr(examples, y_flag_pred):.3f}"
    )

    _write_eval_log(summary_lines, log_path=cfg.MINES_EVALUATE_LOG_PATH)
    return summary_lines


def _adult_fpr(examples, flag_preds):
    """False positive rate on windows that are adult and not a handoff."""
    fp = tn = 0
    for (_, _, _, _, meta), flagged in zip(examples, flag_preds):
        if meta["under_19"] or meta["operator_changed"]:
            continue
        if flagged:
            fp += 1
        else:
            tn += 1
    return fp / (fp + tn) if (fp + tn) else 0.0


def main():
    """Load checkpoint, evaluate scenarios on held-out split, and write log."""
    parser = argparse.ArgumentParser(description="Evaluate saved Dual-Head Kinematic model")
    parser.add_argument("checkpoint", type=Path, nargs="?", default=None)
    parser.add_argument(
        "--source",
        choices=["tacd", "mines"],
        default="tacd",
        help="Evaluation data source (default: tacd).",
    )
    parser.add_argument("--tacd-dir", type=str, default=str(cfg.DEFAULT_TACD_DIR))
    parser.add_argument(
        "--mines-windows-dir",
        type=str,
        default=str(cfg.DEFAULT_MINES_WINDOWS_DIR),
    )
    parser.add_argument("--split", choices=["validation", "test"], default="validation")
    parser.add_argument("--threshold", type=float, default=cfg.DEFAULT_EVAL_THRESHOLD)
    parser.add_argument("--seed", type=int, default=cfg.DEFAULT_SEED)
    args = parser.parse_args()

    if args.checkpoint is None:
        args.checkpoint = (
            cfg.MINES_CHECKPOINT_PATH if args.source == "mines" else cfg.DEFAULT_CHECKPOINT_PATH
        )

    if args.source == "mines":
        evaluate_mines_checkpoint(
            checkpoint_path=args.checkpoint,
            windows_dir=args.mines_windows_dir,
            split_name=args.split,
            threshold=args.threshold,
        )
    else:
        evaluate_tacd_checkpoint(
            checkpoint_path=args.checkpoint,
            tacd_dir=args.tacd_dir,
            seed=args.seed,
            split_name=args.split,
            threshold=args.threshold,
        )


if __name__ == "__main__":
    main()
