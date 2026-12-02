"""Train the gameplay-only MLP without modifying the cursor CNN checkpoint."""

import argparse
from pathlib import Path

import torch
from torch import nn

from modelVF import configs as cfg
from modelVF.pre_training.gameplay_dataset import make_gameplay_loaders
from modelVF.pre_training.gameplay_features import GAMEPLAY_PAIR_FEATURE_NAMES, LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES
from modelVF.pre_training.gameplay_model import GameplayHandoffModel
from modelVF.pre_training.synthetic_gameplay import make_synthetic_gameplay_sessions


def run_epoch(model, loader, loss_fn, optimizer=None):
    model.train(optimizer is not None)
    total_loss = 0.0
    with torch.set_grad_enabled(optimizer is not None):
        for features, labels in loader:
            if optimizer is not None:
                optimizer.zero_grad()
            loss = loss_fn(model(features), labels)
            if optimizer is not None:
                loss.backward()
                optimizer.step()
            total_loss += loss.item() * len(labels)
    return total_loss / len(loader.dataset)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=cfg.GAMEPLAY_DATA_DIR)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--epochs", type=int, default=cfg.GAMEPLAY_EPOCHS)
    parser.add_argument("--batch-size", type=int, default=cfg.GAMEPLAY_BATCH_SIZE)
    parser.add_argument("--learning-rate", type=float, default=cfg.DEFAULT_LEARNING_RATE)
    parser.add_argument("--seed", type=int, default=cfg.DEFAULT_SEED)
    parser.add_argument("--legacy-features", action="store_true", help="reproduce the original four-statistic model")
    parser.add_argument("--no-extra-training", action="store_true", help="use only the original training split")
    parser.add_argument("--extra-training-seed", type=int, default=cfg.GAMEPLAY_EXTRA_TRAIN_SEED)
    parser.add_argument("--extra-training-normal", type=int, default=cfg.GAMEPLAY_EXTRA_TRAIN_NORMAL)
    parser.add_argument("--extra-training-handoffs", type=int, default=cfg.GAMEPLAY_EXTRA_TRAIN_HANDOFFS)
    args = parser.parse_args()
    if args.output is None:
        args.output = cfg.GAMEPLAY_LEGACY_CHECKPOINT_PATH if args.legacy_features else cfg.GAMEPLAY_CHECKPOINT_PATH
    if args.epochs <= 0 or args.batch_size <= 0 or args.learning_rate <= 0:
        parser.error("epochs, batch size and learning rate must be positive")
    if args.output.resolve() == cfg.DEFAULT_CHECKPOINT_PATH.resolve():
        parser.error("gameplay training must not overwrite the cursor checkpoint")
    use_extra = not args.no_extra_training and not args.legacy_features
    if use_extra and (args.extra_training_seed <= 0 or args.extra_training_normal < 1
                      or args.extra_training_handoffs < 1):
        parser.error("extra training needs a distinct positive seed and positive session counts")

    torch.manual_seed(args.seed)
    feature_names = LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES if args.legacy_features else GAMEPLAY_PAIR_FEATURE_NAMES
    additional_sessions = None
    if use_extra:
        additional_sessions = make_synthetic_gameplay_sessions(
            args.extra_training_seed, args.extra_training_normal, args.extra_training_handoffs
        )
        print(f"Additional synthetic training sessions: {len(additional_sessions)} (seed {args.extra_training_seed})", flush=True)
    train, validation, _test, mean, std = make_gameplay_loaders(
        args.data_dir, args.batch_size, args.seed, include_log_bet_fraction=not args.legacy_features,
        extra_train_sessions=additional_sessions,
    )
    model = GameplayHandoffModel(len(feature_names))
    loss_fn = nn.BCEWithLogitsLoss()
    optimizer = torch.optim.Adam(model.parameters(), lr=args.learning_rate)
    best_loss = float("inf")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    print(f"Training windows: {len(train.dataset)}; validation windows: {len(validation.dataset)}", flush=True)
    for epoch in range(1, args.epochs + 1):
        train_loss = run_epoch(model, train, loss_fn, optimizer)
        val_loss = run_epoch(model, validation, loss_fn)
        if val_loss < best_loss:
            best_loss = val_loss
            checkpoint = {
                "model_type": cfg.GAMEPLAY_MODEL_TYPE,
                "model_state": model.state_dict(),
                "feature_names": list(feature_names),
                "baseline_size": cfg.GAMEPLAY_BASELINE_SIZE,
                "window_size": cfg.GAMEPLAY_WINDOW_SIZE,
                "mean": mean,
                "std": std,
                "seed": args.seed,
                "epoch": epoch,
                "validation_loss": val_loss,
            }
            if use_extra:
                checkpoint.update(extra_train_seed=args.extra_training_seed,
                                  extra_train_normal=args.extra_training_normal,
                                  extra_train_handoffs=args.extra_training_handoffs)
            torch.save(checkpoint, args.output)
        print(f"Epoch {epoch}: train loss={train_loss:.4f}, validation loss={val_loss:.4f}", flush=True)
    print(f"Best validation loss: {best_loss:.4f}; saved to {args.output}", flush=True)


if __name__ == "__main__":
    main()
