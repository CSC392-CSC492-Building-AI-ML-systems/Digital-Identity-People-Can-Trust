"""Run all pretraining pipeline stages end-to-end from a single entry point.

Executes:
1. TACD log parsing and demographic filtering (``preprocess_tacd.py``)
2. Biomechanical minor/handoff augmentation and dataset loader creation (``augment_minors.py``, ``dataset.py``)
3. Dual-Head 1D-CNN training with ``AdamW`` + cosine LR decay and checkpoint saving (``train.py``)
4. Held-out split evaluation across all behavioral scenarios (``evaluate.py``)
"""

from datetime import datetime, timezone
from pathlib import Path
import argparse
import sys
import torch
from torch import nn

_MODEL_VF_DIR = str(Path(__file__).resolve().parents[1])
_PRE_TRAIN_DIR = str(Path(__file__).resolve().parent)
for _p in (_MODEL_VF_DIR, _PRE_TRAIN_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import configs as cfg
from preprocess_tacd import load_tacd_sessions
from dataset import make_loaders
from mines_dataset import make_mines_loaders
from model import KinematicDualModel
from train import run_epoch
from evaluate import evaluate_mines_checkpoint, evaluate_tacd_checkpoint


def _write_pipeline_log(log_path, lines):
    """Write pipeline orchestration log entries to disk and print to stdout.

    :param log_path: Destination log file path.
    :type log_path: Path
    :param lines: Lines to record in the pipeline log.
    :type lines: list[str]
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    ts_str = datetime.now(timezone.utc).isoformat()
    formatted = [f"[{ts_str}] {line}" for line in lines]
    with open(log_path, "w", encoding="utf-8") as f:
        f.write("\n".join(formatted) + "\n")
    for line in formatted:
        print(line, flush=True)


def _append_train_summary(log_path, lines):
    """Append training progress and summary lines to the training log file.

    :param log_path: Path to the training log file.
    :type log_path: Path
    :param lines: Lines to append.
    :type lines: list[str]
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    ts_str = datetime.now(timezone.utc).isoformat()
    formatted = [f"[{ts_str}] {line}" for line in lines]
    with open(log_path, "a", encoding="utf-8") as f:
        f.write("\n".join(formatted) + "\n")
    for line in formatted:
        print(line, flush=True)


def main():
    """Execute all pretraining steps sequentially and write all summary logs."""
    parser = argparse.ArgumentParser(description="Run full pretraining pipeline for modelVF")
    parser.add_argument(
        "--source",
        choices=["tacd", "mines"],
        default="tacd",
        help="Training/eval data source (default: tacd).",
    )
    parser.add_argument("--tacd-dir", type=Path, default=cfg.DEFAULT_TACD_DIR)
    parser.add_argument(
        "--mines-windows-dir",
        type=Path,
        default=cfg.DEFAULT_MINES_WINDOWS_DIR,
    )
    parser.add_argument("--epochs", type=int, default=cfg.DEFAULT_EPOCHS)
    parser.add_argument("--batch-size", type=int, default=cfg.DEFAULT_BATCH_SIZE)
    parser.add_argument("--learning-rate", type=float, default=cfg.DEFAULT_LEARNING_RATE)
    parser.add_argument("--weight-decay", type=float, default=cfg.DEFAULT_WEIGHT_DECAY)
    parser.add_argument("--seed", type=int, default=cfg.DEFAULT_SEED)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument(
        "--eval-split",
        choices=["validation", "test"],
        default=cfg.DEFAULT_EVAL_SPLIT,
    )
    parser.add_argument("--threshold", type=float, default=cfg.DEFAULT_EVAL_THRESHOLD)
    args = parser.parse_args()

    if args.output is None:
        args.output = (
            cfg.MINES_CHECKPOINT_PATH if args.source == "mines" else cfg.DEFAULT_CHECKPOINT_PATH
        )

    train_log = cfg.MINES_TRAIN_LOG_PATH if args.source == "mines" else cfg.TRAIN_LOG_PATH

    _write_pipeline_log(
        cfg.PIPELINE_LOG_PATH,
        [
            "FULL PRETRAINING PIPELINE STARTED",
            f"Source: {args.source}",
            f"TACD directory: {args.tacd_dir}",
            f"Mines windows: {args.mines_windows_dir}",
            f"Checkpoint output: {args.output}",
            f"Logs directory: {cfg.PRETRAINING_LOGS_DIR}",
        ],
    )

    torch.manual_seed(args.seed)

    if args.source == "mines":
        train_loader, val_loader, _, mean, std, pair_lists = make_mines_loaders(
            windows_dir=args.mines_windows_dir,
            batch_size=args.batch_size,
            write_log=True,
        )
        training_tag = "mines_central_pretrain"
        y_m = torch.tensor([ex[2] for ex in pair_lists["train"]], dtype=torch.float32)
        y_h = torch.tensor([ex[3] for ex in pair_lists["train"]], dtype=torch.float32)
        pos_m = float(y_m.sum().clamp(min=1.0))
        neg_m = float((1.0 - y_m).sum().clamp(min=1.0))
        pos_h = float(y_h.sum().clamp(min=1.0))
        neg_h = float((1.0 - y_h).sum().clamp(min=1.0))
        loss_fn_minor = nn.BCEWithLogitsLoss(pos_weight=torch.tensor([neg_m / pos_m]))
        loss_fn_handoff = nn.BCEWithLogitsLoss(pos_weight=torch.tensor([neg_h / pos_h]))
    else:
        # Stage 1: Parse TACD sessions and write step1 log
        try:
            load_tacd_sessions(tacd_dir=args.tacd_dir, write_log=True)
        except FileNotFoundError as exc:
            _write_pipeline_log(cfg.PIPELINE_LOG_PATH, [f"Stage 1 warning: {exc}"])

        # Stage 2 & 3: Augment minor/handoff windows, split by user, and write step2 & step3 logs
        train_loader, val_loader, _, mean, std = make_loaders(
            tacd_dir=args.tacd_dir,
            batch_size=args.batch_size,
            seed=args.seed,
            write_log=True,
        )
        training_tag = "central_pretrain"
        loss_fn_minor = nn.BCEWithLogitsLoss()
        loss_fn_handoff = nn.BCEWithLogitsLoss()

    # Stage 4: Train Dual-Head 1D-CNN with AdamW + CosineAnnealingLR and write step4 log
    if train_log.exists():
        train_log.unlink()

    _append_train_summary(
        train_log,
        [
            "STEP 4 START: Training Dual-Head 1D-CNN",
            f"Source: {args.source} | Epochs: {args.epochs} | Batch size: {args.batch_size} | "
            f"LR: {args.learning_rate} | Weight decay: {args.weight_decay} | Seed: {args.seed}",
        ],
    )

    model = KinematicDualModel()
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=args.learning_rate, weight_decay=args.weight_decay
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs)
    best_val_loss = float("inf")
    best_epoch = 0

    for epoch in range(args.epochs):
        train_loss = run_epoch(model, train_loader, loss_fn_minor, loss_fn_handoff, optimizer)
        val_loss = run_epoch(model, val_loader, loss_fn_minor, loss_fn_handoff, optimizer=None)
        scheduler.step()
        saved_note = ""

        if val_loss < best_val_loss:
            best_val_loss = val_loss
            best_epoch = epoch + 1
            args.output.parent.mkdir(parents=True, exist_ok=True)
            torch.save(
                {
                    "model_type": cfg.MODEL_TYPE_NAME,
                    "model_state": model.state_dict(),
                    "mean": mean,
                    "std": std,
                    "epoch": epoch + 1,
                    "validation_loss": val_loss,
                    "seed": args.seed,
                    "fl_round": 0,
                    "training": training_tag,
                    "data_source": args.source,
                },
                args.output,
            )
            saved_note = f" -> Saved best checkpoint to {args.output}"

        _append_train_summary(
            train_log,
            [
                f"Epoch {epoch + 1:02d}/{args.epochs:02d} | Train Loss: {train_loss:.4f} | Val Loss: {val_loss:.4f}{saved_note}"
            ],
        )

    _append_train_summary(
        train_log,
        [
            "STEP 4 COMPLETE: Training Finished",
            f"Best validation loss: {best_val_loss:.4f} at epoch {best_epoch}",
            f"Checkpoint saved at: {args.output}",
        ],
    )

    # Stage 5: Evaluate saved checkpoint and write step5 log
    if args.source == "mines":
        evaluate_mines_checkpoint(
            checkpoint_path=args.output,
            windows_dir=args.mines_windows_dir,
            split_name=args.eval_split,
            threshold=args.threshold,
        )
    else:
        evaluate_tacd_checkpoint(
            checkpoint_path=args.output,
            tacd_dir=args.tacd_dir,
            seed=args.seed,
            split_name=args.eval_split,
            threshold=args.threshold,
        )

    _write_pipeline_log(
        cfg.PIPELINE_LOG_PATH,
        [
            "FULL PRETRAINING PIPELINE COMPLETED SUCCESSFULLY",
            f"Source: {args.source}",
            f"Best validation loss: {best_val_loss:.4f} (epoch {best_epoch})",
            f"Checkpoint ready at: {args.output}",
        ],
    )


if __name__ == "__main__":
    main()