"""Literature-grounded synthesizer for minor, senior-like and control cursor trajectories.

TACD participants are adults (18+), so minor-like streams are synthesised from real
adult streams. Each parameter comes from a published measurement, or is marked in
``configs.py`` as an assumption:

* Movement time: Fitts throughput (Sanchez et al., 2025, PeerJ 13:e19433). Adults
  reach 6.46 +/- 1.05 bits/s, adolescents (14-15) 5.88 +/- 0.64 and children (5-6)
  3.84 +/- 0.95. For a fixed task MT = ID / TP, so every movement is slowed by
  TP_adult / TP_group, evaluated at the source adult's own speed percentile.
* Accuracy: error rates in the same study (adults 6.81 %, adolescents 5.06 %,
  children 17.07 %). Children miss about 10 points more often; adolescents do not
  differ from adults, so they receive no extra error.
* Corrections: in the stochastic optimised-submovement model (Meyer et al., 1988,
  as applied by Hernandez et al., 2012, Clin Biomech 27:910), a primary submovement
  that misses is followed by a corrective submovement. Its duration follows Fitts'
  law at the group's throughput.
* Seniors: older adults move ~41 % slower with ~43 % more corrective submovements
  and more primary undershoots, but reach similar final accuracy (Hernandez et al.,
  2012). They are synthesised as *adult* hard negatives so that slowness alone
  cannot be learned as a minor cue.
* Segmentation: movements start and end at 10 % of peak speed (Hernandez et al.,
  2012), a velocity-threshold method reviewed by Jackson et al. (2023, Front
  Rehabil Sci 4:1130847).
* Sampling: every synthetic stream is resampled exactly like the live client
  (``frontend_ui/src/telemetry/sampler.ts``: one point per 150 ms tick, only when
  the rounded position changed), so inter-sample timing cannot reveal the label.
  A ``processed_adult`` control goes through the same pipeline without changes.
"""

from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
import math
import sys
import numpy as np
import torch

_MODEL_VF_DIR = str(Path(__file__).resolve().parents[1])
_PRE_TRAIN_DIR = str(Path(__file__).resolve().parent)
for _p in (_MODEL_VF_DIR, _PRE_TRAIN_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import configs as cfg
from features import extract_windows_from_stream

_STD_NORMAL = NormalDist()


def _write_augment_log(lines):
    """Persist step summary lines for minor trajectory augmentation to disk.

    :param lines: Summary lines to write into the augmentation log file.
    :type lines: list[str]
    :return: Path to the log file.
    :rtype: Path
    """
    log_path = cfg.PRETRAINING_LOGS_DIR / cfg.AUGMENT_LOG_FILENAME
    log_path.parent.mkdir(parents=True, exist_ok=True)
    ts_str = datetime.now(timezone.utc).isoformat()
    formatted = [f"[{ts_str}] {line}" for line in lines]
    with open(log_path, "w", encoding="utf-8") as f:
        f.write("\n".join(formatted) + "\n")
    for line in formatted:
        print(line, flush=True)
    return log_path


# ---------------------------------------------------------------- parameters

def _endpoint_geometry():
    """Return ``(tolerance, adult_sigma)`` as fractions of movement amplitude.

    Treats a movement as a Fitts task of the study's mean difficulty, so the
    implied target half-width is ``W / 2 = A / 2**ID``. With Gaussian endpoints
    the adult error rate gives ``ER = P(|error| > W / 2)``, which fixes the
    adult endpoint standard deviation.

    :return: Tuple ``(tolerance, adult_sigma)``.
    :rtype: tuple[float, float]
    """
    tolerance = 1.0 / (2.0 ** cfg.SYNTH_TASK_MEAN_ID_BITS)
    adult_z = _STD_NORMAL.inv_cdf(1.0 - cfg.SYNTH_ADULT_ERROR_RATE / 2.0)
    return tolerance, tolerance / adult_z


def profile_parameters(profile, speed_z=0.0):
    """Derive synthesis parameters for one profile at a given speed percentile.

    ``speed_z`` is the source adult's speed as a standard-normal z-score. It is
    mapped to the same percentile of the target group, so a fast adult becomes
    a fast child rather than an average one.

    :param profile: ``MINOR_PROFILE_YOUNG``, ``MINOR_PROFILE_OLDER``,
        ``SYNTH_PROFILE_SENIOR`` or ``SYNTH_PROFILE_ADULT_CONTROL``.
    :type profile: str
    :param speed_z: Source adult's speed z-score.
    :type speed_z: float
    :return: Dictionary with ``mt_scale`` (movement-time multiplier),
        ``throughput`` (bits/s, for corrective submovements), ``miss_prob``
        (extra probability that a primary submovement misses), ``miss_sigma``
        and ``deflect_sigma`` (fractions of amplitude), ``undershoot_only`` and
        ``tolerance``.
    :rtype: dict
    :raises ValueError: For an unknown profile.
    """
    z = float(np.clip(speed_z, -cfg.SYNTH_SPEED_Z_CLIP, cfg.SYNTH_SPEED_Z_CLIP))
    tolerance, adult_sigma = _endpoint_geometry()
    adult_mu, adult_sd = cfg.SYNTH_ADULT_THROUGHPUT
    adult_tp = max(0.25 * adult_mu, adult_mu + z * adult_sd)
    params = {
        "mt_scale": 1.0,
        "throughput": adult_tp,
        "miss_prob": 0.0,
        "miss_sigma": adult_sigma,
        "deflect_sigma": 0.0,
        "undershoot_only": False,
        "tolerance": tolerance,
    }

    if profile == cfg.SYNTH_PROFILE_ADULT_CONTROL:
        return params

    if profile == cfg.SYNTH_PROFILE_SENIOR:
        young_mu, young_sd = cfg.SYNTH_SENIOR_YOUNG_SPEED
        old_mu, old_sd = cfg.SYNTH_SENIOR_OLDER_SPEED
        mt_scale = max(0.25 * young_mu, young_mu + z * young_sd) / max(0.25 * old_mu, old_mu + z * old_sd)
        params.update(
            mt_scale=mt_scale,
            throughput=adult_tp / mt_scale,
            miss_prob=cfg.SYNTH_SENIOR_EXTRA_CORRECTION_FRACTION * cfg.SYNTH_ADULT_ERROR_RATE,
            undershoot_only=True,
        )
        return params

    if profile not in cfg.SYNTH_GROUP_THROUGHPUT:
        raise ValueError(f"Unknown synthesis profile: {profile!r}")

    group_mu, group_sd = cfg.SYNTH_GROUP_THROUGHPUT[profile]
    group_tp = max(0.25 * group_mu, group_mu + z * group_sd)
    group_er = cfg.SYNTH_GROUP_ERROR_RATE[profile]
    sigma_ratio = (
        _STD_NORMAL.inv_cdf(1.0 - cfg.SYNTH_ADULT_ERROR_RATE / 2.0)
        / _STD_NORMAL.inv_cdf(1.0 - group_er / 2.0)
    )
    params.update(
        mt_scale=adult_tp / group_tp,
        throughput=group_tp,
        miss_prob=max(0.0, group_er - cfg.SYNTH_ADULT_ERROR_RATE),
        miss_sigma=adult_sigma * sigma_ratio,
        # The source trace already carries adult endpoint noise; add only the excess.
        deflect_sigma=adult_sigma * math.sqrt(max(0.0, sigma_ratio ** 2 - 1.0)),
    )
    return params


# -------------------------------------------------------------- segmentation

def _clean_events(events):
    """Return events as floats with strictly increasing timestamps and idle holds.

    Throttled loggers (TACD's evtrack and the live client both use 150 ms) record
    nothing while the cursor is still, so a long gap means "idle, then moved
    within the last interval". A hold point at the previous position one
    interval before the next sample stops interpolation from inventing a slow
    drift across the pause.

    :param events: Sequence of ``(x, y, timestamp)`` samples.
    :type events: list[tuple[float, float, float | int]]
    :return: Cleaned ``(x, y, timestamp)`` float tuples.
    :rtype: list[tuple[float, float, float]]
    """
    interval = cfg.SYNTH_SAMPLE_INTERVAL_MS
    cleaned = []
    for x, y, ts in events:
        x, y, ts = float(x), float(y), float(ts)
        if cleaned and ts <= cleaned[-1][2]:
            continue
        if cleaned and ts - cleaned[-1][2] > 1.5 * interval:
            cleaned.append((cleaned[-1][0], cleaned[-1][1], ts - interval))
        cleaned.append((x, y, ts))
    return cleaned


def segment_movements(events):
    """Split a cursor stream into movements with a velocity threshold.

    Consecutive steps faster than ``SYNTH_MOVE_SPEED_FLOOR_PX_MS`` (and not
    separated by a gap over ``SYNTH_MAX_STEP_GAP_MS``) form a candidate movement.
    Its onset and offset are then trimmed to the first and last step at or above
    ``SYNTH_ONSET_FRACTION_OF_PEAK`` of its peak speed.

    :param events: Chronological ``(x, y, timestamp)`` samples with increasing timestamps.
    :type events: list[tuple[float, float, float]]
    :return: ``(start_index, end_index)`` event pairs, one per movement.
    :rtype: list[tuple[int, int]]
    """
    n = len(events)
    speeds = [0.0] * n
    moving = [False] * n
    for k in range(1, n):
        dt = events[k][2] - events[k - 1][2]
        if dt <= 0:
            continue
        speeds[k] = math.hypot(events[k][0] - events[k - 1][0], events[k][1] - events[k - 1][1]) / dt
        moving[k] = dt <= cfg.SYNTH_MAX_STEP_GAP_MS and speeds[k] >= cfg.SYNTH_MOVE_SPEED_FLOOR_PX_MS

    segments = []
    k = 1
    while k < n:
        if not moving[k]:
            k += 1
            continue
        first = k
        while k < n and moving[k]:
            k += 1
        last = k - 1
        threshold = cfg.SYNTH_ONSET_FRACTION_OF_PEAK * max(speeds[first:last + 1])
        while first < last and speeds[first] < threshold:
            first += 1
        while last > first and speeds[last] < threshold:
            last -= 1
        segments.append((first - 1, last))  # step k runs from event k-1 to event k
    return segments


def _median_movement_speed(events):
    """Median amplitude / duration over the stream's movements, or ``None``."""
    events = _clean_events(events)
    speeds = []
    for start, end in segment_movements(events):
        duration = events[end][2] - events[start][2]
        amplitude = math.hypot(events[end][0] - events[start][0], events[end][1] - events[start][1])
        if duration > 0 and amplitude > 0:
            speeds.append(amplitude / duration)
    return float(np.median(speeds)) if speeds else None


def _session_speed_z_scores(sessions):
    """Rank sessions by median movement speed and convert ranks to normal z-scores.

    :param sessions: Session dictionaries with an ``events`` list.
    :type sessions: list[dict]
    :return: One z-score per session (0.0 when it has no movements).
    :rtype: list[float]
    """
    medians = [_median_movement_speed(s["events"]) for s in sessions]
    valid = sorted((m, i) for i, m in enumerate(medians) if m is not None)
    z_scores = [0.0] * len(sessions)
    for rank, (_, idx) in enumerate(valid):
        z_scores[idx] = _STD_NORMAL.inv_cdf((rank + 0.5) / len(valid))
    return z_scores


# ----------------------------------------------------------------- synthesis

def _smooth_blend(tau):
    """Quintic 0-to-1 blend with zero velocity and acceleration at both ends."""
    tau = min(1.0, max(0.0, tau))
    return tau ** 3 * (10.0 - 15.0 * tau + 6.0 * tau ** 2)


def _primary_error(params, amplitude, rng):
    """Sample a primary submovement's endpoint error along and across its axis.

    With probability ``miss_prob`` the movement misses: the along-axis error is
    drawn from the tail of ``N(0, miss_sigma)`` beyond the tolerance (undershoot
    only for seniors). Otherwise only the excess deflection noise is applied,
    kept inside the tolerance.

    :return: Tuple ``(along_px, across_px, missed)``.
    :rtype: tuple[float, float, bool]
    """
    tolerance_px = params["tolerance"] * amplitude
    deflect_px = params["deflect_sigma"] * amplitude
    across = float(rng.normal(0.0, deflect_px)) if deflect_px > 0 else 0.0

    if rng.random() < params["miss_prob"]:
        sigma_px = params["miss_sigma"] * amplitude
        low = _STD_NORMAL.cdf(tolerance_px / sigma_px)
        magnitude = sigma_px * _STD_NORMAL.inv_cdf(min(float(rng.uniform(low, 1.0)), 1.0 - 1e-9))
        sign = -1.0 if params["undershoot_only"] or rng.random() < 0.5 else 1.0
        return sign * magnitude, across, True

    along = float(np.clip(rng.normal(0.0, deflect_px), -tolerance_px, tolerance_px)) if deflect_px > 0 else 0.0
    return along, across, False


def _correction_duration_ms(error_px, tolerance_px, throughput):
    """Fitts' law duration of a corrective submovement: MT = log2(2D / W) / TP."""
    index_of_difficulty = math.log2(max(1.0, error_px / tolerance_px))
    return max(cfg.SYNTH_SAMPLE_INTERVAL_MS, 1000.0 * index_of_difficulty / throughput)


def resample_like_client(points, interval_ms=None):
    """Sample a dense trajectory the way the live client does.

    Mirrors ``nextSample`` in ``frontend_ui/src/telemetry/sampler.ts``: one tick
    every ``interval_ms``, the position rounded to whole pixels, and a point
    emitted only when the rounded position changed.

    :param points: Chronological ``(x, y, t)`` points with increasing ``t``.
    :type points: list[tuple[float, float, float]]
    :param interval_ms: Tick interval; defaults to ``SYNTH_SAMPLE_INTERVAL_MS``.
    :type interval_ms: float or None
    :return: Resampled ``(x, y, t)`` points.
    :rtype: list[tuple[float, float, float]]
    """
    if len(points) < 2:
        return list(points)
    interval_ms = interval_ms or cfg.SYNTH_SAMPLE_INTERVAL_MS
    arr = np.asarray(points, dtype=float)
    ticks = np.arange(arr[0, 2], arr[-1, 2] + 1e-9, interval_ms)
    xs = np.rint(np.interp(ticks, arr[:, 2], arr[:, 0]))
    ys = np.rint(np.interp(ticks, arr[:, 2], arr[:, 1]))
    keep = np.ones(len(ticks), dtype=bool)
    keep[1:] = (xs[1:] != xs[:-1]) | (ys[1:] != ys[:-1])
    return [(float(x), float(y), float(t)) for x, y, t in zip(xs[keep], ys[keep], ticks[keep])]


def synthesize_trajectory(events, rng, profile, width=None, height=None, speed_z=0.0, stats=None):
    """Transform a real adult stream into a profile-specific stream.

    Pauses keep their timing. Each movement is slowed by ``mt_scale``, its path
    is smoothly deflected toward a sampled primary endpoint error, and a miss
    adds corrective submovements back to the original endpoint. The result is
    clamped to the viewport and resampled like the live client.

    :param events: Chronological ``(x, y, timestamp)`` samples of one adult session.
    :type events: list[tuple[float, float, float | int]]
    :param rng: NumPy random generator instance.
    :type rng: numpy.random.Generator
    :param profile: Synthesis profile (see :func:`profile_parameters`).
    :type profile: str
    :param width: Viewport width in pixels, used for clamping.
    :type width: int or None
    :param height: Viewport height in pixels, used for clamping.
    :type height: int or None
    :param speed_z: Source adult's speed z-score among its cohort.
    :type speed_z: float
    :param stats: Optional dictionary that receives ``movements`` and ``corrections``
        counts and the total ``correction_ms``.
    :type stats: dict or None
    :return: Synthesised ``(x, y, timestamp)`` trajectory.
    :rtype: list[tuple[float, float, float]]
    """
    points = _clean_events(events)
    if len(points) < cfg.MIN_TRAJECTORY_EVENTS:
        return points

    params = profile_parameters(profile, speed_z)
    movement_end_at = {start: end for start, end in segment_movements(points)}
    dense = []
    offset = np.zeros(2)
    t_new = points[0][2]
    dense.append((points[0][0] + offset[0], points[0][1] + offset[1], t_new))
    movements = corrections = 0
    correction_ms = 0.0

    k = 1
    while k < len(points):
        start = k - 1
        end = movement_end_at.get(start)
        if end is None:
            # Pause or slow drift: keep timing, carry the cursor's current offset.
            t_new += points[k][2] - points[k - 1][2]
            dense.append((points[k][0] + offset[0], points[k][1] + offset[1], t_new))
            k += 1
            continue

        p0 = np.array(points[start][:2])
        p1 = np.array(points[end][:2])
        amplitude = float(np.linalg.norm(p1 - p0))
        if amplitude < 1.0:
            movement_end_at.pop(start)
            continue

        movements += 1
        axis = (p1 - p0) / amplitude
        normal = np.array([-axis[1], axis[0]])
        along, across, missed = _primary_error(params, amplitude, rng)
        error = along * axis + across * normal
        start_offset = offset.copy()
        t0, t1 = points[start][2], points[end][2]

        # Primary submovement: slowed, deflected toward the erroneous endpoint.
        for j in range(start + 1, end + 1):
            blend = _smooth_blend((points[j][2] - t0) / (t1 - t0))
            t_new += (points[j][2] - points[j - 1][2]) * params["mt_scale"]
            pos = np.array(points[j][:2]) + start_offset * (1.0 - blend) + error * blend
            dense.append((pos[0], pos[1], t_new))
        offset = error

        # Corrective submovements until the endpoint is within tolerance.
        tolerance_px = params["tolerance"] * amplitude
        n_fix = 0
        while missed and n_fix < cfg.SYNTH_MAX_CORRECTIONS:
            distance = float(np.linalg.norm(offset))
            residual = rng.normal(0.0, params["miss_sigma"] * distance, size=2)
            duration = _correction_duration_ms(distance, tolerance_px, params["throughput"])
            steps = max(2, int(round(duration / cfg.SYNTH_DENSE_STEP_MS)))
            begin = offset.copy()
            for s in range(1, steps + 1):
                blend = _smooth_blend(s / steps)
                pos = p1 + begin * (1.0 - blend) + residual * blend
                dense.append((pos[0], pos[1], t_new + duration * s / steps))
            t_new += duration
            correction_ms += duration
            offset = residual
            n_fix += 1
            missed = float(np.linalg.norm(offset)) > tolerance_px
        corrections += n_fix
        k = end + 1

    arr = np.asarray(dense, dtype=float)
    low = cfg.MIN_SYNTH_COORD_PX
    arr[:, 0] = np.clip(arr[:, 0], low, (width - 1) if width else np.inf)
    arr[:, 1] = np.clip(arr[:, 1], low, (height - 1) if height else np.inf)

    if stats is not None:
        stats["movements"] = stats.get("movements", 0) + movements
        stats["corrections"] = stats.get("corrections", 0) + corrections
        stats["correction_ms"] = stats.get("correction_ms", 0.0) + correction_ms
    return resample_like_client([tuple(p) for p in arr])


def perturb_trajectory_to_minor(events, rng, profile=cfg.MINOR_PROFILE_YOUNG, width=None,
                                height=None, speed_z=0.0, stats=None):
    """Synthesise a minor-like trajectory from a real adult ``(x, y, timestamp)`` stream.

    :param events: Sequence of ``(x, y, timestamp)`` cursor samples.
    :type events: list[tuple[float, float, float | int]]
    :param rng: NumPy random generator instance.
    :type rng: numpy.random.Generator
    :param profile: ``MINOR_PROFILE_YOUNG`` (children 5-6) or ``MINOR_PROFILE_OLDER``
        (adolescents 14-15).
    :type profile: str
    :param width: Viewport width in pixels, used for clamping.
    :type width: int or None
    :param height: Viewport height in pixels, used for clamping.
    :type height: int or None
    :param speed_z: Source adult's speed z-score among its cohort.
    :type speed_z: float
    :param stats: Optional dictionary that receives movement and correction counts.
    :type stats: dict or None
    :return: Synthesised ``(x, y, timestamp)`` trajectory.
    :rtype: list[tuple[float, float, float]]
    """
    return synthesize_trajectory(events, rng, profile, width=width, height=height,
                                 speed_z=speed_z, stats=stats)


def make_synthetic_minor_window_tensor(adult_window_tensor: torch.Tensor, mean=None, std=None,
                                       mt_scale=None) -> torch.Tensor:
    """Create a synthetic minor-like normalized window tensor as a negative anchor.

    When ``mean`` and ``std`` are given, the window is de-normalised and slowed
    physically: slowing a path by a factor ``k`` divides velocity by ``k``,
    acceleration by ``k**2`` and jerk by ``k**3``. Angle and log-dt stay
    unchanged because the live client samples every 150 ms whatever the speed.
    ``k`` defaults to the children's mean movement-time ratio (about 1.68).
    Without ``mean`` and ``std``, the previous normalised-space heuristic is kept
    for callers that have not been updated.

    :param adult_window_tensor: Normalized window tensor of shape ``(T, 5)``.
    :type adult_window_tensor: torch.Tensor
    :param mean: Per-channel training mean used to normalise the window.
    :type mean: torch.Tensor or None
    :param std: Per-channel training standard deviation.
    :type std: torch.Tensor or None
    :param mt_scale: Movement-time multiplier ``k``.
    :type mt_scale: float or None
    :return: Perturbed minor-anchor tensor of shape ``(T, 5)``.
    :rtype: torch.Tensor
    """
    if mean is None or std is None:
        noise = torch.randn_like(adult_window_tensor) * cfg.SYNTH_MINOR_NOISE_STD
        perturbed = adult_window_tensor.clone() + noise
        perturbed[:, 0] *= cfg.SYNTH_MINOR_VEL_MULT
        perturbed[:, 1] *= cfg.SYNTH_MINOR_ACC_MULT
        perturbed[:, 2] *= cfg.SYNTH_MINOR_JERK_MULT
        return perturbed

    k = mt_scale or profile_parameters(cfg.MINOR_PROFILE_YOUNG)["mt_scale"]
    raw = adult_window_tensor * std + mean
    scaled = raw.clone()
    scaled[:, 0] = raw[:, 0] / k
    scaled[:, 1] = raw[:, 1] / k ** 2
    scaled[:, 2] = raw[:, 2] / k ** 3
    normalized = (scaled - mean) / std
    return normalized + torch.randn_like(normalized) * cfg.SYNTH_MINOR_NOISE_STD

def build_training_pairs(adult_sessions, seed=cfg.DEFAULT_SEED, write_log=False):
    """Build labeled ``(base_win, curr_win, y_minor, y_handoff, meta)`` training pairs.

    Every adult stream is first passed through the synthesis pipeline unchanged
    (``SYNTH_PROFILE_ADULT_CONTROL``), so adults, minors and seniors share the same
    sampling and processing and only the behaviour differs. Produces five scenarios:
    - ``normal_adult``: Same adult across windows (``y_minor=0, y_handoff=0``).
    - ``child_starts``: Synthesized minor from window 1 (``y_minor=1, y_handoff=0``).
    - ``adult_to_minor_handoff``: Adult baseline to minor current (``y_minor=1, y_handoff=1``).
    - ``adult_to_adult_handoff``: Adult baseline to different adult (``y_minor=0, y_handoff=1``).
    - ``senior_like``: Slower, undershooting, more-corrective adult (``y_minor=0,
      y_handoff=0``), so slowness alone cannot predict the minor label.

    Minor profiles alternate between 13-15 and 16-18.

    :param adult_sessions: List of preprocessed adult session dictionaries.
    :type adult_sessions: list[dict]
    :param seed: Random seed for reproducible augmentation.
    :type seed: int
    :param write_log: Whether to write a summary log file for this augmentation run.
    :type write_log: bool
    :return: List of training pair tuples.
    :rtype: list[tuple]
    """
    rng = np.random.default_rng(seed)
    examples = []
    counts = {
        "normal_adult": 0,
        "child_starts": 0,
        "adult_to_minor_handoff": 0,
        "adult_to_adult_handoff": 0,
        cfg.SYNTH_PROFILE_SENIOR: 0,
    }
    profile_stats = {}

    if not adult_sessions:
        return examples

    speed_z = _session_speed_z_scores(adult_sessions)

    # Adults through the same pipeline as minors and seniors, with nothing changed.
    adult_windows = []
    for idx, session in enumerate(adult_sessions):
        adult_events = synthesize_trajectory(
            session["events"], rng, cfg.SYNTH_PROFILE_ADULT_CONTROL, width=session["width"],
            height=session["height"], speed_z=speed_z[idx],
        )
        adult_windows.append(extract_windows_from_stream(
            adult_events, width=session["width"], height=session["height"]
        ))

    for idx, session in enumerate(adult_sessions):
        w_list = adult_windows[idx]
        if len(w_list) < cfg.MIN_SESSION_WINDOWS:
            continue
        base_win = w_list[0]

        for cur_win in w_list[1:]:
            examples.append((
                base_win,
                cur_win,
                cfg.DP_VERIFIED_MINOR_LABEL,
                cfg.DP_VERIFIED_HANDOFF_LABEL,
                {"scenario": "normal_adult", "is_senior": session["is_senior"]},
            ))
            counts["normal_adult"] += 1

        profile = cfg.MINOR_PROFILE_YOUNG if idx % 2 == 0 else cfg.MINOR_PROFILE_OLDER
        minor_events = perturb_trajectory_to_minor(
            session["events"], rng, profile=profile, width=session["width"],
            height=session["height"], speed_z=speed_z[idx],
            stats=profile_stats.setdefault(profile, {}),
        )
        minor_windows = extract_windows_from_stream(
            minor_events, width=session["width"], height=session["height"]
        )

        if len(minor_windows) >= cfg.MIN_SESSION_WINDOWS:
            minor_base = minor_windows[0]
            for m_win in minor_windows[1:]:
                examples.append((
                    minor_base,
                    m_win,
                    cfg.DP_ANCHOR_MINOR_LABEL,
                    cfg.DP_VERIFIED_HANDOFF_LABEL,
                    {"scenario": "child_starts", "is_senior": False, "profile": profile},
                ))
                counts["child_starts"] += 1

            for m_win in minor_windows[1:]:
                examples.append((
                    base_win,
                    m_win,
                    cfg.DP_ANCHOR_MINOR_LABEL,
                    cfg.DP_ANCHOR_HANDOFF_LABEL,
                    {"scenario": "adult_to_minor_handoff", "is_senior": False, "profile": profile},
                ))
                counts["adult_to_minor_handoff"] += 1

        control = cfg.SYNTH_PROFILE_SENIOR
        control_events = synthesize_trajectory(
            session["events"], rng, control, width=session["width"],
            height=session["height"], speed_z=speed_z[idx],
            stats=profile_stats.setdefault(control, {}),
        )
        control_windows = extract_windows_from_stream(
            control_events, width=session["width"], height=session["height"]
        )
        if len(control_windows) >= cfg.MIN_SESSION_WINDOWS:
            control_base = control_windows[0]
            for c_win in control_windows[1:]:
                examples.append((
                    control_base,
                    c_win,
                    cfg.DP_VERIFIED_MINOR_LABEL,
                    cfg.DP_VERIFIED_HANDOFF_LABEL,
                    {"scenario": control, "is_senior": True},
                ))
                counts[control] += 1

        other_idx = (idx + 1) % len(adult_sessions)
        other_session = adult_sessions[other_idx]
        for other_win in adult_windows[other_idx][cfg.ADULT_HANDOFF_WINDOW_SLICE]:
            examples.append((
                base_win,
                other_win,
                cfg.DP_VERIFIED_MINOR_LABEL,
                cfg.DP_ANCHOR_HANDOFF_LABEL,
                {"scenario": "adult_to_adult_handoff", "is_senior": other_session["is_senior"]},
            ))
            counts["adult_to_adult_handoff"] += 1

    if write_log:
        lines = [
            "STEP 2 SUMMARY: Literature-Grounded Minor, Senior & Handoff Pair Generation",
            f"Input adult sessions: {len(adult_sessions)} | Seed: {seed}",
        ]
        lines += [f"{name} pairs: {count}" for name, count in counts.items()]
        for name, st in profile_stats.items():
            moves = st.get("movements", 0)
            rate = st.get("corrections", 0) / moves if moves else 0.0
            mt = profile_parameters(name)["mt_scale"]
            lines.append(f"profile {name}: movements {moves} | corrective submovements/movement "
                         f"{rate:.3f} | movement-time scale at median speed {mt:.2f}")
        lines.append(f"Total training pairs generated: {len(examples)}")
        _write_augment_log(lines)

    return examples