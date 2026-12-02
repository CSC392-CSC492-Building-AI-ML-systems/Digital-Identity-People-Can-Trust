"""Evaluate the optional-input inference facade separately on both datasets.

This is a branch-preservation check, not a joint multimodal evaluation: neither
dataset contains synchronized inputs for both branches.
"""

import argparse
from pathlib import Path

import torch

from modelVF import configs as cfg
from modelVF.inference.combined_inference import CombinedScorer
from modelVF.pre_training.augment_minors import build_training_pairs
from modelVF.pre_training.dataset import get_session_splits
from modelVF.pre_training.evaluate_gameplay import score_sessions, summarize_alerts
from modelVF.pre_training.gameplay_dataset import get_gameplay_session_splits
from modelVF.pre_training.preprocess_tacd import load_tacd_sessions


def evaluate_cursor(combined, tacd_dir, seed, split_index, threshold):
    sessions = get_session_splits(tacd_dir=tacd_dir, seed=seed)[split_index]
    examples = build_training_pairs(sessions, seed=seed + split_index, write_log=False)
    if not examples:
        raise ValueError("No cursor evaluation examples")
    base = torch.tensor([example[0] for example in examples], dtype=torch.float32)
    current = torch.tensor([example[1] for example in examples], dtype=torch.float32)
    result = combined.predict(cursor_pair=(base, current))
    if result["gameplay_handoff_score"] is not None:
        raise AssertionError("Missing gameplay modality must not produce a score")

    # Compare against the original CNN's direct forward pass, using identical inputs.
    cursor = combined.cursor
    with torch.no_grad():
        reference_m, reference_h = cursor.model((base - cursor.mean) / cursor.std,
                                                (current - cursor.mean) / cursor.std)
    torch.testing.assert_close(result["minor_score"], reference_m.sigmoid(), rtol=0, atol=0)
    torch.testing.assert_close(result["cursor_handoff_score"], reference_h.sigmoid(), rtol=0, atol=0)
    flagged = (result["minor_score"] >= threshold) | (result["cursor_handoff_score"] >= threshold)

    stats = {scenario: [0, 0] for scenario in (
        "normal_adult", "senior_adult", "child_starts", "adult_to_minor_handoff", "adult_to_adult_handoff",
    )}
    for example, alert in zip(examples, flagged.tolist()):
        meta = example[-1]
        scenario = meta["scenario"]
        categories = [scenario]
        if scenario == "normal_adult" and meta["is_senior"]:
            categories.append("senior_adult")
        for category in categories:
            stats[category][0] += int(alert)
            stats[category][1] += 1
    return stats


def evaluate_gameplay(combined, data_dir, seed, split_index, threshold, consecutive_windows):
    sessions = get_gameplay_session_splits(data_dir, seed)[split_index]

    def score(vectors):
        result = combined.predict(gameplay_features=vectors)
        if result["minor_score"] is not None or result["cursor_handoff_score"] is not None:
            raise AssertionError("Missing cursor modality must not produce a score")
        reference = combined.gameplay.score_features(vectors)
        torch.testing.assert_close(result["gameplay_handoff_score"], reference, rtol=0, atol=0)
        return result["gameplay_handoff_score"]

    return summarize_alerts(score_sessions(score, sessions,
                                           include_log_bet_fraction=combined.gameplay.include_log_bet_fraction),
                            threshold, consecutive_windows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cursor-checkpoint", type=Path, default=cfg.DEFAULT_CHECKPOINT_PATH)
    parser.add_argument("--gameplay-checkpoint", type=Path, default=cfg.GAMEPLAY_CHECKPOINT_PATH)
    parser.add_argument("--tacd-dir", type=Path, default=cfg.DEFAULT_TACD_DIR)
    parser.add_argument("--gameplay-data-dir", type=Path, default=cfg.GAMEPLAY_DATA_DIR)
    parser.add_argument("--split", choices=("validation", "test"), default="test")
    parser.add_argument("--threshold", type=float, default=cfg.DEFAULT_EVAL_THRESHOLD,
                        help="cursor branch threshold (unchanged)")
    parser.add_argument("--gameplay-threshold", type=float, default=cfg.GAMEPLAY_ALERT_THRESHOLD)
    parser.add_argument("--gameplay-consecutive-windows", type=int,
                        default=cfg.GAMEPLAY_ALERT_CONSECUTIVE_WINDOWS)
    args = parser.parse_args()
    if not 0 <= args.threshold <= 1:
        parser.error("threshold must be between 0 and 1")
    if not 0 <= args.gameplay_threshold <= 1 or args.gameplay_consecutive_windows < 1:
        parser.error("invalid gameplay alert policy")
    if not (args.tacd_dir / cfg.TACD_PARTICIPANTS_FILENAME).is_file() or not (args.tacd_dir / cfg.TACD_LOGS_SUBDIR).is_dir():
        parser.error("TACD data is required for this evaluation; synthetic fallback is not appropriate")
    if len(load_tacd_sessions(args.tacd_dir, write_log=False)) < cfg.MIN_REAL_SESSIONS_BEFORE_FALLBACK:
        parser.error("Not enough usable TACD sessions; synthetic fallback is not appropriate")

    combined = CombinedScorer.from_checkpoints(args.cursor_checkpoint, args.gameplay_checkpoint)
    cursor_checkpoint = torch.load(args.cursor_checkpoint, map_location="cpu", weights_only=True)
    gameplay_checkpoint = torch.load(args.gameplay_checkpoint, map_location="cpu", weights_only=True)
    split_index = 1 if args.split == "validation" else 2

    print(f"Independent modality evaluation: {args.split}, threshold={args.threshold}")
    print("Cursor-only, window-pair alert rates:")
    for scenario, (alerts, total) in evaluate_cursor(
        combined, args.tacd_dir, cursor_checkpoint["seed"], split_index, args.threshold
    ).items():
        rate = f"{alerts / total:.1%}" if total else "n/a"
        print(f"  {scenario}: {alerts}/{total} ({rate})")

    print(f"Gameplay-only, session-level alerts (threshold={args.gameplay_threshold}, "
          f"consecutive windows={args.gameplay_consecutive_windows}):")
    stats = evaluate_gameplay(combined, args.gameplay_data_dir, gameplay_checkpoint["seed"],
                              split_index, args.gameplay_threshold, args.gameplay_consecutive_windows)
    print(f"  Normal sessions flagged: {stats['normal_alerts']}/{stats['normal']}")
    print(f"  Before-handoff alerts: {stats['pre_alerts']}/{stats['handoffs']}")
    print(f"  Handoffs detected: {stats['detected']}/{stats['handoffs']}")
    print(f"  Mean detection delay: {stats['mean_delay']} actions")
    print("Combined facade preserves both standalone outputs exactly.")
    print("Joint accuracy cannot be evaluated without paired cursor and gameplay data.")


if __name__ == "__main__":
    main()
