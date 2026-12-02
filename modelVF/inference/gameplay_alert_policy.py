"""Experimental persistence filter for gameplay-only handoff scores.

Instantiate one filter per session. This does not modify the CNN or the live
access-control policy; it only converts a sequence of gameplay scores into
candidate alerts for evaluation or future shadow-mode use.
"""

from dataclasses import dataclass, field
import math

from modelVF import configs as cfg


@dataclass
class GameplayAlertPolicy:
    threshold: float = cfg.GAMEPLAY_ALERT_THRESHOLD
    consecutive_windows: int = cfg.GAMEPLAY_ALERT_CONSECUTIVE_WINDOWS
    _last_step: int | None = field(default=None, init=False, repr=False)
    _streak: int = field(default=0, init=False, repr=False)

    def __post_init__(self):
        if not math.isfinite(self.threshold) or not 0 <= self.threshold <= 1:
            raise ValueError("threshold must be between 0 and 1")
        if (not isinstance(self.consecutive_windows, int)
                or isinstance(self.consecutive_windows, bool)
                or self.consecutive_windows < 1):
            raise ValueError("consecutive_windows must be a positive integer")

    def observe(self, step: int, score: float | None) -> bool:
        """Alert only after the required number of adjacent high-score windows.

        A low or unavailable score resets the streak. Skipped action indices
        reset it as well, so repeated or missing evidence cannot count as
        consecutive observations.
        """
        if score is not None and (not math.isfinite(score) or not 0 <= score <= 1):
            raise ValueError("score must be between 0 and 1 or None")
        if self._last_step is not None:
            if step <= self._last_step:
                raise ValueError("gameplay steps must be strictly increasing")
            if step != self._last_step + 1:
                self._streak = 0
        self._last_step = step

        if score is None or score < self.threshold:
            self._streak = 0
        else:
            self._streak += 1
        return self._streak >= self.consecutive_windows
