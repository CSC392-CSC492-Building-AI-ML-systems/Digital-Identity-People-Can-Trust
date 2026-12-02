"""Evaluate the gameplay branch on independent synthetic sessions."""

import argparse
from pathlib import Path
from statistics import mean

import torch

from modelVF import configs as cfg
from modelVF.inference.gameplay_alert_policy import GameplayAlertPolicy
from modelVF.pre_training.gameplay_dataset import get_gameplay_session_splits, handoff_step
from modelVF.pre_training.gameplay_features import make_gameplay_features
from modelVF.pre_training.gameplay_model import GameplayScorer
from modelVF.pre_training.synthetic_gameplay import make_synthetic_gameplay_sessions


def score_sessions(score_features, sessions, *, include_log_bet_fraction=True):
    """Return window steps, probabilities and handoff step for every session."""
    scored = []
    for rows in sessions:
        windows = make_gameplay_features(rows, include_log_bet_fraction=include_log_bet_fraction)
        if not windows:
            raise ValueError(f"Session {rows[0]['session_id']} has no complete gameplay windows")
        steps, vectors = zip(*windows)
        scored.append((steps, score_features(vectors).tolist(), handoff_step(rows)))
    return scored


def summarize_alerts(scored, threshold, consecutive_windows=1):
    normal = normal_alerts = handoffs = pre_alerts = detected = 0
    delays = []
    for steps, scores, switch in scored:
        policy = GameplayAlertPolicy(threshold, consecutive_windows)
        alerts = [step for step, score in zip(steps, scores) if policy.observe(step, score)]
        if switch is None:
            normal += 1
            normal_alerts += bool(alerts)
        else:
            handoffs += 1
            pre_alerts += any(step < switch for step in alerts)
            post_alerts = [step for step in alerts if step >= switch]
            if post_alerts:
                detected += 1
                delays.append(post_alerts[0] - switch)
    return {
        "normal": normal, "normal_alerts": normal_alerts,
        "handoffs": handoffs, "pre_alerts": pre_alerts,
        "detected": detected, "mean_delay": mean(delays) if delays else None,
    }


def rank_validation_policies(scored, *, max_normal_alerts=None, max_pre_alerts=None):
    """Rank a fixed validation-only grid under explicit alert constraints.

    By default preserve baseline detections and minimize false alarms. With a
    normal-session false-alert budget, instead maximize detections within that
    budget. Break ties by the secondary metric and then detection delay.
    """
    baseline = summarize_alerts(scored, 0.65, 1)
    # A false-alarm budget changes the objective to maximizing detection.
    # Otherwise use the original preservation-of-detection search.
    budgeted = max_normal_alerts is not None
    pre_budget = baseline['pre_alerts'] if max_pre_alerts is None else max_pre_alerts
    thresholds = (tuple(i / 20 for i in range(7, 20)) if budgeted else
                  (0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.95))
    candidates = []
    for threshold in thresholds:
        for windows in range(1, 6):
            stats = summarize_alerts(scored, threshold, windows)
            acceptable = (stats['normal_alerts'] <= max_normal_alerts if budgeted else
                          stats['detected'] >= baseline['detected'])
            if acceptable and stats['pre_alerts'] <= pre_budget:
                candidates.append((threshold, windows, stats))
    candidates.sort(key=lambda entry: (
        *((-entry[2]['detected'], entry[2]['normal_alerts']) if budgeted else
          (entry[2]['normal_alerts'], -entry[2]['detected'])),
        entry[2]['mean_delay'] if entry[2]['mean_delay'] is not None else float('inf'),
        entry[1], entry[0],
    ))
    return baseline, candidates


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=cfg.GAMEPLAY_CHECKPOINT_PATH)
    parser.add_argument("--data-dir", type=Path, default=cfg.GAMEPLAY_DATA_DIR)
    parser.add_argument("--split", choices=("validation", "test"), default="validation")
    parser.add_argument("--threshold", type=float, default=cfg.GAMEPLAY_ALERT_THRESHOLD)
    parser.add_argument("--consecutive-windows", type=int, default=cfg.GAMEPLAY_ALERT_CONSECUTIVE_WINDOWS)
    parser.add_argument("--sweep", action="store_true", help="rank alert policies on validation data only")
    parser.add_argument("--max-normal-alerts", type=int, help="for a validation sweep, maximize recall under this budget")
    parser.add_argument("--max-pre-alerts", type=int, help="optional pre-handoff alert count budget")
    parser.add_argument("--synthetic-seed", type=int, help="evaluate independently generated sessions instead of the original split")
    parser.add_argument("--synthetic-normal", type=int, default=1500)
    parser.add_argument("--synthetic-handoffs", type=int, default=300)
    args = parser.parse_args()
    if not 0 <= args.threshold <= 1:
        parser.error("threshold must be between 0 and 1")
    if args.consecutive_windows < 1:
        parser.error("consecutive windows must be positive")
    if args.sweep and args.split != "validation":
        parser.error("policy sweeps are restricted to the validation split")
    if any(budget is not None and budget < 0 for budget in (args.max_normal_alerts, args.max_pre_alerts)):
        parser.error("alert budgets must be non-negative")
    checkpoint = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    scorer = GameplayScorer.from_checkpoint(args.checkpoint)
    if args.synthetic_seed is not None:
        if args.synthetic_seed <= 0 or args.synthetic_seed == checkpoint.get("extra_train_seed"):
            parser.error("provide a fresh synthetic seed distinct from training seeds")
        sessions = make_synthetic_gameplay_sessions(args.synthetic_seed, args.synthetic_normal, args.synthetic_handoffs)
    else:
        sessions = get_gameplay_session_splits(args.data_dir, checkpoint["seed"])[1 if args.split == "validation" else 2]
    scored = score_sessions(scorer.score_features, sessions, include_log_bet_fraction=scorer.include_log_bet_fraction)
    if args.sweep:
        baseline, candidates = rank_validation_policies(
            scored, max_normal_alerts=args.max_normal_alerts, max_pre_alerts=args.max_pre_alerts)
        print(f"Original validation policy (0.65, 1 window): {baseline}")
        print("Validation candidates meeting the alert constraints:")
        for threshold, windows, stats in candidates:
            print(f"  {threshold:.2f} x {windows}: {stats}")
        return
    stats = summarize_alerts(scored, args.threshold, args.consecutive_windows)
    source = f"independent synthetic seed {args.synthetic_seed}" if args.synthetic_seed is not None else "original data"
    print(f"Split: {args.split} ({source}); threshold: {args.threshold}; consecutive windows: {args.consecutive_windows}")
    print(f"Normal sessions flagged: {stats['normal_alerts']}/{stats['normal']}")
    print(f"Handoff sessions flagged before switch: {stats['pre_alerts']}/{stats['handoffs']}")
    print(f"Handoffs detected: {stats['detected']}/{stats['handoffs']}")
    print(f"Mean delay among detected handoffs: {stats['mean_delay']} actions")


if __name__ == "__main__":
    main()
