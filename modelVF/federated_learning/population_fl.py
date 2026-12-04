"""Population federated learning for the owner-profile detector.

Sessions contribute a clipped, count-stripped, noised channel profile (never raw
clicks). The aggregator assigns each contribution to the nearest existing
population slot and blends means into ``OWNER_POPULATION_FL_PATH``.

This is not CNN weight FedAvg; it updates the shared "other players" prior used
by ``OwnerSession.for_owner``.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import numpy as np

_PROJECT_ROOT = str(Path(__file__).resolve().parents[2])
_MODEL_VF = str(Path(__file__).resolve().parents[1])
_INFERENCE = str(Path(__file__).resolve().parents[1] / "inference")
for _p in (_PROJECT_ROOT, _MODEL_VF, _INFERENCE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from modelVF import configs as cfg
except ImportError:
    import configs as cfg

try:
    from modelVF.inference.owner_profile import CHANNELS
except ImportError:  # running with modelVF/ on sys.path
    from owner_profile import CHANNELS


def _clip_ranges():
    return getattr(cfg, "FL_PROFILE_CLIP", {})


def profile_to_jsonable(profile: dict) -> dict:
    """Convert ``{channel: (centre, spread, count)}`` to JSON lists."""
    return {channel: [float(centre), float(spread), int(count)]
            for channel, (centre, spread, count) in profile.items()}


def profile_from_jsonable(raw: dict) -> dict:
    """Inverse of :func:`profile_to_jsonable`."""
    out = {}
    for channel, values in raw.items():
        if channel not in CHANNELS:
            continue
        if not isinstance(values, (list, tuple)) or len(values) < 2:
            continue
        centre, spread = float(values[0]), float(values[1])
        count = int(values[2]) if len(values) > 2 else int(cfg.FL_POPULATION_COUNT_VALUE)
        out[channel] = (centre, spread, count)
    return out


def privatize_profile(profile: dict, *, rng: random.Random | None = None) -> dict:
    """Clip centres/spreads, drop real counts, add Gaussian noise.

    Returns a new profile dict suitable for FL submit. Unknown channels are
    ignored. Empty input raises ``ValueError``.
    """
    if not profile:
        raise ValueError("profile is empty")
    rng = rng or random.Random()
    noise = float(cfg.FL_POPULATION_NOISE_STD)
    count_value = int(cfg.FL_POPULATION_COUNT_VALUE)
    clips = _clip_ranges()
    private = {}
    for channel, (centre, spread, _count) in profile.items():
        if channel not in CHANNELS:
            continue
        lo, hi = clips.get(channel, (centre - 5.0, centre + 5.0))
        centre = min(hi, max(lo, float(centre)))
        # Spreads are positive; keep a small floor and clip to a wide upper band.
        spread = float(spread)
        spread = max(0.05, min(spread, max(0.05, hi - lo)))
        centre += rng.gauss(0.0, noise)
        spread = max(0.05, spread + rng.gauss(0.0, noise))
        centre = min(hi, max(lo, centre))
        private[channel] = (centre, spread, count_value)
    if not private:
        raise ValueError("profile has no usable channels")
    return private


def _vectorize(profile: dict, channels: list[str]) -> np.ndarray:
    """Centres for ``channels``; missing channels use 0."""
    return np.asarray([profile[c][0] if c in profile else 0.0 for c in channels], dtype=np.float64)


def _nearest_slot(profile: dict, population: list[dict], channels: list[str]) -> int:
    vec = _vectorize(profile, channels)
    best_i, best_d = 0, float("inf")
    for i, other in enumerate(population):
        dist = float(np.linalg.norm(vec - _vectorize(other, channels)))
        if dist < best_d:
            best_i, best_d = i, dist
    return best_i


def _blend_channel(old, new_vals, blend: float):
    """Blend one channel tuple with a list of contribution tuples."""
    oc, os, on = old
    centres = [v[0] for v in new_vals]
    spreads = [v[1] for v in new_vals]
    nc = float(np.mean(centres))
    ns = float(np.mean(spreads))
    return (
        (1.0 - blend) * oc + blend * nc,
        max(0.05, (1.0 - blend) * os + blend * ns),
        max(on, int(cfg.FL_POPULATION_COUNT_VALUE)),
    )


class PopulationAggregator:
    """Buffers privatized profiles and blends them into the FL population file."""

    def __init__(
        self,
        base_population_path: Path | None = None,
        fl_population_path: Path | None = None,
        round_size: int | None = None,
        blend: float | None = None,
    ):
        self.base_path = Path(base_population_path or cfg.OWNER_POPULATION_PATH)
        self.fl_path = Path(fl_population_path or cfg.OWNER_POPULATION_FL_PATH)
        self.round_size = int(round_size or cfg.FL_POPULATION_ROUND_SIZE)
        self.blend = float(cfg.FL_POPULATION_BLEND if blend is None else blend)
        self.pending: list[dict] = []
        self.round_number = 0
        self.threshold = float(cfg.OWNER_ALERT_THRESHOLD)
        self.population: list[dict] = []
        self.channels = list(CHANNELS)
        self._load()

    def _load(self):
        source = self.fl_path if self.fl_path.is_file() else self.base_path
        if not source.is_file():
            raise FileNotFoundError(f"No population file at {source}")
        data = json.loads(source.read_text(encoding="utf-8"))
        self.channels = list(data.get("channels") or CHANNELS)
        self.population = [profile_from_jsonable(p) for p in data.get("players", [])]
        if not self.population:
            raise ValueError(f"Population file {source} has no players")
        self.round_number = int(data.get("fl_round", 0))
        self.threshold = float(data.get("threshold", cfg.OWNER_ALERT_THRESHOLD))

    def get_global_payload(self) -> dict:
        return {
            "fl_round": self.round_number,
            "threshold": self.threshold,
            "channels": self.channels,
            "population": [profile_to_jsonable(p) for p in self.population],
            "pending_buffer": len(self.pending),
            "required_for_round": self.round_size,
        }

    def submit_profile(self, raw_profile: dict, max_score=None) -> dict:
        """Accept one privatized profile dict (JSON lists or tuples)."""
        if not isinstance(raw_profile, dict):
            raise ValueError("profile must be an object")
        profile = profile_from_jsonable(raw_profile) if raw_profile else {}
        # Re-privatize defensively in case a client skipped noise.
        profile = privatize_profile(profile)
        self.pending.append(profile)
        buffered = len(self.pending)
        if buffered >= self.round_size:
            self._apply_round()
            return {
                "status": "aggregated_new_population",
                "fl_round": self.round_number,
                "pending_buffer": 0,
                "population_path": str(self.fl_path),
            }
        return {
            "status": "buffered_for_population_fl",
            "fl_round": self.round_number,
            "pending_buffer": buffered,
            "required_for_round": self.round_size,
        }

    def _apply_round(self):
        if not self.pending:
            return
        buckets = [[] for _ in self.population]
        for profile in self.pending:
            idx = _nearest_slot(profile, self.population, self.channels)
            buckets[idx].append(profile)

        updated = []
        for i, slot in enumerate(self.population):
            contribs = buckets[i]
            if not contribs:
                updated.append(dict(slot))
                continue
            # Group contribution values by channel present on the slot or contrib.
            channel_sets = set(slot) | set().union(*(c.keys() for c in contribs))
            new_slot = dict(slot)
            for channel in channel_sets:
                if channel not in CHANNELS:
                    continue
                values = [c[channel] for c in contribs if channel in c]
                if not values:
                    continue
                old = slot.get(channel, (values[0][0], values[0][1], cfg.FL_POPULATION_COUNT_VALUE))
                new_slot[channel] = _blend_channel(old, values, self.blend)
            updated.append(new_slot)

        self.population = updated
        self.pending.clear()
        self.round_number += 1
        self.fl_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "channels": self.channels,
            "source": f"population_fl_round_{self.round_number}",
            "fl_round": self.round_number,
            "threshold": self.threshold,
            "players": [profile_to_jsonable(p) for p in self.population],
        }
        self.fl_path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
