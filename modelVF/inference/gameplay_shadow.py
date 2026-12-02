"""Session-local gameplay scoring, isolated from access control and federated learning."""

from dataclasses import dataclass
import hashlib
import hmac
import json
import math
from threading import Lock

from modelVF import configs as cfg
from modelVF.inference.gameplay_alert_policy import GameplayAlertPolicy
from modelVF.pre_training.gameplay_features import GAMEPLAY_PAIR_FEATURE_NAMES


MAX_GAMEPLAY_PAYLOAD_LENGTH = 4096
MAX_GAMEPLAY_REQUEST_BYTES = 8192


class InvalidGameplaySample(ValueError):
    pass


class InvalidGameplaySignature(ValueError):
    pass


class GameplaySessionClosed(ValueError):
    pass


class GameplayOutOfOrder(ValueError):
    pass


@dataclass(frozen=True)
class GameplaySample:
    step: int
    features: tuple[float, ...]


def decode_signed_sample(user_id, secret, payload, signature):
    """Verify the original serialized payload and validate its exact feature schema."""
    if not isinstance(payload, str) or not 0 < len(payload) <= MAX_GAMEPLAY_PAYLOAD_LENGTH:
        raise InvalidGameplaySample("Invalid gameplay payload")
    if not isinstance(signature, str) or len(signature) != 64 or not signature.isascii():
        raise InvalidGameplaySignature("Invalid gameplay signature")
    signed = f"gameplay:v1|{user_id}|{payload}".encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise InvalidGameplaySignature("Invalid gameplay signature")

    try:
        data = json.loads(payload)
    except (ValueError, RecursionError) as exc:
        raise InvalidGameplaySample("Invalid gameplay JSON") from exc
    if not isinstance(data, dict) or set(data) != {"step", "features"}:
        raise InvalidGameplaySample("Expected an action index and feature vector")
    step, values = data["step"], data["features"]
    if type(step) is not int or not cfg.GAMEPLAY_BASELINE_SIZE + cfg.GAMEPLAY_WINDOW_SIZE <= step <= 2**53 - 1:
        raise InvalidGameplaySample("Invalid gameplay action index")
    if not isinstance(values, list) or len(values) != len(GAMEPLAY_PAIR_FEATURE_NAMES):
        raise InvalidGameplaySample("Invalid gameplay feature count")
    if any(type(value) not in (int, float) for value in values):
        raise InvalidGameplaySample("Gameplay features must be numeric")
    try:
        features = tuple(float(value) for value in values)
    except (ValueError, OverflowError) as exc:
        raise InvalidGameplaySample("Invalid gameplay feature values") from exc
    if any(not math.isfinite(value) or abs(value) > 1e12 for value in features):
        raise InvalidGameplaySample("Invalid gameplay feature values")

    # Validate the two absolute summaries and their signed differences. This
    # catches malformed vectors rather than silently scoring a different schema.
    for offset in (0, 5):
        _, ratio, click_ms, misses, log_fraction = features[offset:offset + 5]
        if not (0 <= ratio <= 1 and click_ms >= 0 and 0 <= misses <= 1
                and 0 <= log_fraction <= math.log(101) + 1e-9):
            raise InvalidGameplaySample("Gameplay summary out of range")
    for i in range(5):
        if not math.isclose(features[10 + i], features[5 + i] - features[i], rel_tol=1e-9, abs_tol=1e-8):
            raise InvalidGameplaySample("Inconsistent gameplay differences")
    return GameplaySample(step, features)


class GameplayShadowSession:
    """Only a policy streak and the latest experimental score are held in memory."""

    def __init__(self):
        self._policy = GameplayAlertPolicy()
        self._lock = Lock()
        self._closed = False
        self._last_step = None
        self.latest = None

    def observe(self, sample, scorer):
        with self._lock:
            if self._closed:
                raise GameplaySessionClosed()
            if self._last_step is not None and sample.step <= self._last_step:
                raise GameplayOutOfOrder()
            prediction = scorer.predict(gameplay_features=sample.features)
            score = float(prediction["gameplay_handoff_score"].item())
            alert = self._policy.observe(sample.step, score)
            self._last_step = sample.step
            self.latest = {"step": sample.step, "gameplay_handoff_score": score, "shadow_alert": alert}
            return dict(self.latest)

    def close(self):
        with self._lock:
            self._closed = True
            self._policy = GameplayAlertPolicy()
            self._last_step = None
            self.latest = None


def submit_gameplay_sample(envelope, sessions, scorer):
    """Process a signed sample without changing any cursor or FL session state.

    Returning plain values and HTTP status codes keeps the integration testable
    independently of Flask and the document verification dependencies.
    """
    if scorer is None:
        return {"error": "Gameplay shadow scoring unavailable"}, 503
    if not isinstance(envelope, dict) or set(envelope) != {"user_id", "payload", "signature"}:
        return {"error": "Invalid gameplay request"}, 400
    user_id = envelope["user_id"]
    if not isinstance(user_id, str):
        return {"error": "Invalid gameplay request"}, 400
    session = sessions.get(user_id)
    if not session or session.get("status") != "verified":
        return {"error": "Invalid session"}, 401
    monitor, secret = session.get("gameplay_shadow"), session.get("hmac_secret")
    if not isinstance(monitor, GameplayShadowSession) or not isinstance(secret, str):
        return {"error": "Gameplay shadow scoring unavailable"}, 503

    try:
        sample = decode_signed_sample(user_id, secret, envelope["payload"], envelope["signature"])
        result = monitor.observe(sample, scorer)
    except InvalidGameplaySignature:
        return {"error": "Invalid gameplay signature"}, 403
    except InvalidGameplaySample:
        return {"error": "Invalid gameplay sample"}, 400
    except GameplayOutOfOrder:
        return {"error": "Gameplay action already processed"}, 409
    except GameplaySessionClosed:
        return {"error": "Gameplay session closed"}, 410
    except (ValueError, RuntimeError, TypeError, AttributeError):
        return {"error": "Gameplay scoring unavailable"}, 503
    return {"mode": "shadow", **result}, 200
