"""Extract gameplay statistics for the optional handoff-model input.

Each row describes one bet action in chronological order, with the same units
as the original synthetic gameplay dataset:

- gap_s: seconds since the preceding bet (strictly positive)
- bet: amount wagered
- balance_before: balance immediately before the bet (strictly positive)
- click_ms: duration of the associated click in milliseconds
- misclick: 1 for a missed click, 0 otherwise

An action must have all five fields. Missing measurements must not be treated
as zero; the caller should withhold the gameplay input until it has enough
complete records. This module does not infer age, generate labels, collect
telemetry, or change the existing cursor-only model.
"""

import math
from pathlib import Path
import sys

_MODEL_VF_DIR = str(Path(__file__).resolve().parents[1])
if _MODEL_VF_DIR not in sys.path:
    sys.path.insert(0, _MODEL_VF_DIR)

import configs as cfg


LEGACY_GAMEPLAY_FEATURE_NAMES = (
    "mean_log_gap_s",
    "mean_bet_fraction",
    "mean_click_ms",
    "misclick_rate",
)
# The log transform compresses rare large wager fractions while retaining the
# original arithmetic mean as a complementary statistic. No additional raw
# telemetry is needed, and zero wagers remain well-defined.
GAMEPLAY_FEATURE_NAMES = LEGACY_GAMEPLAY_FEATURE_NAMES + ("mean_log_bet_fraction",)


def _pair_feature_names(names):
    return tuple(
        f"{prefix}_{name}"
        for prefix in ("baseline", "recent", "difference")
        for name in names
    )


LEGACY_GAMEPLAY_PAIR_FEATURE_NAMES = _pair_feature_names(LEGACY_GAMEPLAY_FEATURE_NAMES)
GAMEPLAY_PAIR_FEATURE_NAMES = _pair_feature_names(GAMEPLAY_FEATURE_NAMES)


def _numeric(row, name):
    try:
        value = float(row[name])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid or missing gameplay field: {name}") from exc
    if not math.isfinite(value):
        raise ValueError(f"Gameplay field must be finite: {name}")
    return value


def summarize_gameplay(rows, *, include_log_bet_fraction=True):
    """Return gameplay averages in schema order (five, or four for legacy)."""
    if not rows:
        raise ValueError("At least one gameplay action is required")

    values = []
    for row in rows:
        gap = _numeric(row, "gap_s")
        bet = _numeric(row, "bet")
        balance = _numeric(row, "balance_before")
        click_ms = _numeric(row, "click_ms")
        misclick = _numeric(row, "misclick")

        if gap <= 0 or balance <= 0:
            raise ValueError("gap_s and balance_before must be positive")
        if not 0 <= bet <= balance:
            raise ValueError("bet must be between zero and balance_before")
        if click_ms < 0:
            raise ValueError("click_ms must be non-negative")
        if misclick not in (0, 1):
            raise ValueError("misclick must be 0 or 1")

        fraction = bet / balance
        row_values = (math.log(gap), fraction, click_ms, misclick)
        if include_log_bet_fraction:
            row_values += (math.log1p(100 * fraction),)
        values.append(row_values)

    return [math.fsum(column) / len(values) for column in zip(*values)]


def _check_window_sizes(baseline_size, window_size):
    if any(
        not isinstance(size, int) or isinstance(size, bool) or size <= 0
        for size in (baseline_size, window_size)
    ):
        raise ValueError("Gameplay window sizes must be positive integers")


def _combine(baseline, recent):
    return baseline + recent + [
        current - original for original, current in zip(baseline, recent)
    ]


def latest_gameplay_features(
    rows,
    baseline_size=cfg.GAMEPLAY_BASELINE_SIZE,
    window_size=cfg.GAMEPLAY_WINDOW_SIZE,
    *,
    include_log_bet_fraction=True,
):
    """Return 15 baseline/recent/difference values, or None during warm-up.

    Both windows contain completed actions from the same session. The baseline
    is the first ``baseline_size`` actions and the recent window is the last
    ``window_size`` actions; they never overlap.
    """
    _check_window_sizes(baseline_size, window_size)
    if len(rows) < baseline_size + window_size:
        return None

    baseline = summarize_gameplay(rows[:baseline_size], include_log_bet_fraction=include_log_bet_fraction)
    recent = summarize_gameplay(rows[-window_size:], include_log_bet_fraction=include_log_bet_fraction)
    return _combine(baseline, recent)


def make_gameplay_features(
    rows,
    baseline_size=cfg.GAMEPLAY_BASELINE_SIZE,
    window_size=cfg.GAMEPLAY_WINDOW_SIZE,
    *,
    include_log_bet_fraction=True,
):
    """Return (step, feature vector) for each complete historical window.

    For offline training, rows must additionally contain an integer ``step``
    and arrive sorted by step. Each result uses only data available at that
    step, not future actions or the dataset's age/handoff labels.
    """
    _check_window_sizes(baseline_size, window_size)
    if len(rows) < baseline_size + window_size:
        return []

    baseline = summarize_gameplay(rows[:baseline_size], include_log_bet_fraction=include_log_bet_fraction)
    result = []
    for end in range(baseline_size + window_size, len(rows) + 1):
        recent = summarize_gameplay(rows[end - window_size:end], include_log_bet_fraction=include_log_bet_fraction)
        result.append((int(rows[end - 1]["step"]), _combine(baseline, recent)))
    return result
