"""Reuse the original simulator for independent synthetic training/evaluation sets."""

from pathlib import Path
import sys

from modelVF import configs as cfg


def make_synthetic_gameplay_sessions(seed, normal_count, handoff_count):
    """Generate complete sessions with the existing persona assumptions.

    Different seeds generate separate simulated participants, but do not
    constitute external validation against real behavioural data.
    """
    if seed < 0 or normal_count < 1 or handoff_count < 1:
        raise ValueError("A non-negative seed and positive session counts are required")
    source = str(cfg.PROJECT_ROOT_DIR / "old code" / "model" / "src")
    if not Path(source, "generate_data.py").is_file():
        raise FileNotFoundError("Original synthetic gameplay generator was not found")
    sys.path.insert(0, source)
    try:
        from generate_data import generate
        normal, handoff = generate(seed, normal_count, handoff_count)
    finally:
        sys.path.pop(0)

    return [group.to_dict("records") for frame in (normal, handoff)
            for _, group in frame.groupby("session_id", sort=True)]
