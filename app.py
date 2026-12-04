"""Flask application server for identity verification, credential issuance, and play monitoring.

Coordinates document verification sessions, the telemetry session lifecycle,
HMAC-SHA256 checks on every telemetry message, and the owner-profile handoff
detector (``modelVF.inference.owner_profile``).

For signed-in players, the browser builds, stores and scores the owner profile.
The server supplies the comparison population (preferring population FL when that
server is up, otherwise the base file) and handles re-verification. A normal
session end may forward a device-saved owner profile into population FL after
server-side privatization. Handoff stops and FL outages never block play.
The server-side scorer remains available to legacy unsigned sessions.
"""

from pathlib import Path
import sys
from flask import Flask, Request, request, jsonify
from werkzeug.exceptions import RequestEntityTooLarge
from io import BytesIO
import hmac
import hashlib
import json
import math
import secrets
import threading
import time

_PROJECT_ROOT = str(Path(__file__).resolve().parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import requests

from zkp import user_identaty_util, zkp_util
from modelVF import configs as cfg
from modelVF.inference import owner_profile
from modelVF.federated_learning.population_fl import (
    privatize_profile,
    profile_from_jsonable,
    profile_to_jsonable,
)
import auth_db


def _setting(name, default):
    """Read an app setting from modelVF/configs.py, with the team's default."""
    return getattr(cfg, name, default)


VERIFICATION_TTL_SECONDS = _setting('VERIFICATION_TTL_SECONDS', 600)
FINISHED_VERIFICATION_STATUSES = _setting('FINISHED_VERIFICATION_STATUSES', {'processing', 'verified', 'underage'})
ALLOWED_DOC_MIMETYPES = _setting('ALLOWED_DOC_MIMETYPES', {'image/jpeg', 'image/png', 'image/webp'})
MAX_DOCUMENT_BYTES = _setting('MAX_DOCUMENT_BYTES', 10 * 1024 * 1024)
APP_SERVER_PORT = _setting('APP_SERVER_PORT', 5050)


class InMemoryUploadRequest(Request):
    """Request class that keeps uploaded files in RAM.

    Werkzeug spools uploads larger than 500 KB to a temporary file on disk.
    A licence photo must never touch the disk, so uploads are held in a
    BytesIO instead; MAX_CONTENT_LENGTH below bounds the memory used.
    """

    def _get_file_stream(self, total_content_length, content_type, filename=None, content_length=None):
        return BytesIO()


app = Flask(__name__)
app.request_class = InMemoryUploadRequest
app.config['MAX_CONTENT_LENGTH'] = MAX_DOCUMENT_BYTES + 64 * 1024
auth_db.init_db()

# Profiles of other players (no identities), loaded once. Each session's
# owner is compared with these to decide whether play has changed hands.
_population_path = Path(cfg.OWNER_POPULATION_PATH)
if not _population_path.is_absolute():
    _population_path = Path(_PROJECT_ROOT) / _population_path  # independent of the working directory
try:
    POPULATION = owner_profile.load_population(_population_path)
except (OSError, ValueError, KeyError) as exc:
    raise RuntimeError(
        f"Could not load the owner-profile population file ({_population_path}): {exc}"
    ) from exc
if not POPULATION:
    raise RuntimeError(f"The population file {_population_path} contains no players.")

# One long-lived issuer key signs every credential (see zkp_util).
ISSUER_PRIVATE_PEM, ISSUER_PUBLIC_PEM = zkp_util.load_or_create_issuer_key()

# A verification may restart its telemetry session (page reloads; React
# StrictMode starts twice per page load in development) until its TTL ends.
# Each restart replaces the previous session, so only one is ever live.
MAX_STARTS_PER_VERIFICATION = 6

# Appended to a stop so the client's stop screen tells the player what to do:
# reloading starts a session, which fails, which leads to a new scan.
STOP_GUIDANCE = 'Reload the page to verify your age again.'
HANDOFF_REASON = "This doesn't look like the same player who started the session."

# Set to True once the client sends signed /api/session/end requests.
# Until then signatures are optional.
REQUIRE_SIGNED_SESSION_END = False

# In-session enrolment. owner_profile.build_profile() takes "visits"; inside a
# session a visit is one round, which starts with a bet (clicks before the
# first bet belong to the first round). The profile is built from at least
# ENROLL_VISITS finished rounds holding at least ENROLL_MIN_MEASUREMENTS
# measurements; short rounds simply extend enrolment. In simulation, 60
# measurements (about six Mines rounds) halved false stops of the same player
# compared with 20, without slowing detection of a different player.
ENROLL_VISITS = 3
ENROLL_MIN_MEASUREMENTS = 60
ENROLL_MAX_MEASUREMENTS = 2000  # memory bound while enrolling

# HMAC-SHA256 of the raw request body, hex encoded, sent in this header.
SIGNATURE_HEADER = 'X-Telemetry-Signature'

active_sessions = {}
verification_sessions = {}
_sessions_lock = threading.Lock()

# token -> {"id": int, "username": str}
auth_tokens = {}


def _issue_auth_token(user: dict) -> str:
    token = secrets.token_urlsafe(24)
    auth_tokens[token] = {"id": user["id"], "username": user["username"], "created_at": user["created_at"]}
    return token


def _auth_user_from_request():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    token = header[7:].strip()
    return auth_tokens.get(token)


@app.route('/api/auth/register', methods=['POST'])
def register():
    """Create a new user account and return a session token."""
    data = request.get_json(silent=True) or {}
    username = data.get('username', '')
    password = data.get('password', '')
    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify({"error": "Username and password are required."}), 400
    try:
        user = auth_db.create_user(username, password)
    except ValueError as exc:
        status = 409 if "already taken" in str(exc).lower() else 400
        return jsonify({"error": str(exc)}), status
    token = _issue_auth_token(user)
    return jsonify({
        "message": "Registered successfully.",
        "token": token,
        "username": user["username"],
        "user_id": user["id"],
    }), 201


@app.route('/api/auth/login', methods=['POST'])
def login():
    """Authenticate an existing user and return a session token."""
    data = request.get_json(silent=True) or {}
    username = data.get('username', '')
    password = data.get('password', '')
    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify({"error": "Username and password are required."}), 400
    user = auth_db.verify_user(username, password)
    if user is None:
        return jsonify({"error": "Incorrect username or password."}), 401
    token = _issue_auth_token(user)
    return jsonify({
        "message": "Logged in successfully.",
        "token": token,
        "username": user["username"],
        "user_id": user["id"],
    }), 200


@app.route('/api/auth/me', methods=['GET'])
def auth_me():
    """Return the current auth token's username if the token is valid."""
    user = _auth_user_from_request()
    if user is None:
        return jsonify({"error": "Not logged in."}), 401
    return jsonify({"username": user["username"], "user_id": user["id"]}), 200


@app.route('/api/auth/logout', methods=['POST'])
def logout():
    """Drop the bearer token from the in-memory auth table."""
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        auth_tokens.pop(header[7:].strip(), None)
    return jsonify({"message": "Logged out."}), 200


def _verification_session(session_id):
    """Retrieve an active verification session if it has not expired.

    :param session_id: Verification session identifier.
    :type session_id: str
    :return: Verification session dictionary or ``None``.
    :rtype: dict or None
    """
    session = verification_sessions.get(session_id)
    if not session or session['expires_at'] < time.time():
        verification_sessions.pop(session_id, None)
        return None
    return session


def _wipe_upload(document, buffer):
    """Overwrite the upload bytes this process holds, then release them.

    Python cannot guarantee every transient copy (inside the multipart
    parser or Pillow) is zeroed, but those are never written to disk and
    are freed as soon as the request ends.
    """
    buffer[:] = bytes(len(buffer))
    stream = getattr(document, 'stream', None)
    if isinstance(stream, BytesIO):
        with stream.getbuffer() as view:
            view[:] = bytes(len(view))
    document.close()


def _credential_is_valid(verification):
    """Re-verify a stored credential against the pinned issuer key (D1.2)."""
    return zkp_util.check_zkp(
        verification.get('proof_user_id'),
        verification.get('proof_nonce'),
        verification.get('proof'),
        ISSUER_PUBLIC_PEM,
    )


def _retire_verification(session, user_id):
    """Delete the verification that opened this telemetry session.

    Called when the detector stops the session, so the same verification cannot
    open another one; the client must verify the licence again. Caller must
    hold ``_sessions_lock``.
    """
    verification_id = session.get('verification_id')
    verification = verification_sessions.get(verification_id)
    if verification and verification.get('telemetry_user_id') == user_id:
        verification_sessions.pop(verification_id, None)


def _fetch_population_fl_bundle():
    """Pull the latest population (+ threshold) from the population FL server.

    Falls back to the process-wide base population when the FL server is down.
    Returns ``(population, threshold, fl_round)`` where ``fl_round`` is ``-1``
    if the server could not be reached.
    """
    try:
        resp = requests.get(
            f"{cfg.FL_SERVER_URL}{cfg.FL_MODEL_ENDPOINT}",
            timeout=cfg.FL_REQUEST_TIMEOUT_GET,
        )
        if resp.status_code == 200:
            payload = resp.json()
            players = payload.get("population") or []
            population = [profile_from_jsonable(p) for p in players]
            population = [p for p in population if p]
            if population:
                threshold = float(payload.get("threshold", cfg.OWNER_ALERT_THRESHOLD))
                return population, threshold, int(payload.get("fl_round", 0))
    except Exception:
        pass
    return POPULATION, float(cfg.OWNER_ALERT_THRESHOLD), -1


def _submit_population_fl(profile, max_score=None):
    """Send a privatized profile summary to the population FL server."""
    try:
        private = privatize_profile(profile)
        resp = requests.post(
            f"{cfg.FL_SERVER_URL}{cfg.FL_SUBMIT_ENDPOINT}",
            json={
                "profile": profile_to_jsonable(private),
                "max_score": max_score,
            },
            timeout=cfg.FL_REQUEST_TIMEOUT_POST,
        )
        if resp.status_code == 200:
            return resp.json()
        return {"status": "fl_reject", "http_status": resp.status_code}
    except Exception:
        return {"status": "fl_server_unreachable"}


def _new_telemetry_session(verification_id, hmac_secret, population, threshold, fl_round):
    """Fresh per-session state: enrolment buffer, then the owner detector."""
    return {
        "status": "verified",
        "verification_id": verification_id,
        "hmac_secret": hmac_secret,
        "lock": threading.Lock(),
        "last_ts": None,
        # Enrolment: rounds of (t_ms, channel, value) until the profile is built.
        "visits": [[]],
        "visit_has_bet": False,
        "enrolled_measurements": 0,
        # Frozen for the whole session (avoids mid-session population swaps).
        "population": population,
        "threshold": threshold,
        "fl_round": fl_round,
        # Summary kept for population-FL submit on a normal end.
        "enrolled_profile": None,
        "max_score": 0.0,
        # owner_profile.OwnerSession once enrolment is complete.
        "owner": None,
    }


def _wipe_session(session):
    """Drop everything a telemetry session holds."""
    visits = session.get("visits")
    if visits:
        for visit in visits:
            visit.clear()
    session.clear()


@app.errorhandler(RequestEntityTooLarge)
def request_too_large(_exc):
    """Reject oversized uploads with the same JSON shape as other scan errors."""
    error = 'The image must be 10 MB or smaller.'
    session = _verification_session((request.view_args or {}).get('session_id'))
    if session and session['status'] not in FINISHED_VERIFICATION_STATUSES:
        session.update(status='scan_failed', error=error)
    return jsonify({'status': 'scan_failed', 'error': error}), 413


@app.route('/api/verification/sessions', methods=['POST'])
def create_verification_session():
    """Create a new document verification session with a finite TTL.

    :return: JSON containing ``session_id`` and ``expires_in`` with HTTP 201.
    :rtype: tuple[flask.Response, int]
    """
    account = _auth_user_from_request()
    if account is None and "Authorization" in request.headers:
        return jsonify({"error": "Please sign in again."}), 401
    session_id = secrets.token_urlsafe(24)
    verification_sessions[session_id] = {
        "account_id": account["id"] if account is not None else None,
        'status': 'waiting_for_photo',
        'expires_at': time.time() + VERIFICATION_TTL_SECONDS,
        'proof': None,
        'error': None,
    }
    return jsonify({'session_id': session_id, 'expires_in': VERIFICATION_TTL_SECONDS}), 201


@app.route('/api/verification/sessions/<session_id>', methods=['GET'])
def get_verification_session(session_id):
    """Return current status, proof, and error state for a verification session.

    :param session_id: Verification session identifier.
    :type session_id: str
    :return: JSON session state or 404 error.
    :rtype: tuple[flask.Response, int]
    """
    session = _verification_session(session_id)
    if not session:
        return jsonify({'error': 'Verification session expired or was not found.'}), 404
    return jsonify({'status': session['status'], 'proof': session['proof'], 'error': session['error']})


@app.route('/api/verification/sessions/<session_id>/document', methods=['POST'])
def upload_verification_document(session_id):
    """Validate an uploaded ID image, issue a credential for legal adults, and wipe image bytes.

    :param session_id: Verification session identifier.
    :type session_id: str
    :return: JSON verification result and HTTP status code.
    :rtype: tuple[flask.Response, int]
    """
    session = _verification_session(session_id)
    if not session:
        return jsonify({'error': 'Verification session expired or was not found.'}), 404
    if session['status'] in FINISHED_VERIFICATION_STATUSES:
        return jsonify({'error': 'This verification session is already processing or finished.'}), 409

    document = request.files.get('document')
    if not document or not document.filename:
        session.update(status='scan_failed', error='Take or choose a photo of the back of your driver’s licence.')
        return jsonify({'status': session['status'], 'error': session['error']}), 400
    if document.mimetype not in ALLOWED_DOC_MIMETYPES:
        session.update(status='scan_failed', error='Use a JPEG, PNG, or WebP image.')
        return jsonify({'status': session['status'], 'error': session['error']}), 400

    # Read into a buffer we own so it can be overwritten after decoding.
    image_buffer = bytearray(MAX_DOCUMENT_BYTES + 1)
    image_size = document.stream.readinto(image_buffer)
    if image_size > MAX_DOCUMENT_BYTES:
        _wipe_upload(document, image_buffer)
        session.update(status='scan_failed', error='The image must be 10 MB or smaller.')
        return jsonify({'status': session['status'], 'error': session['error']}), 413

    session.update(status='processing', error=None)
    try:
        scan = user_identaty_util.extract_identity_from_image(memoryview(image_buffer)[:image_size])
    except ValueError as exc:
        session.update(status='scan_failed', error=str(exc))
        return jsonify({'status': session['status'], 'error': session['error']}), 400
    except RuntimeError as exc:
        session.update(status='scan_failed', error=str(exc))
        return jsonify({'status': session['status'], 'error': session['error']}), 503
    except Exception:
        app.logger.exception('Document scan failed')
        session.update(status='scan_failed', error='The server could not process this photo. Please try again.')
        return jsonify({'status': session['status'], 'error': session['error']}), 500
    finally:
        # Overwrite the photo bytes as soon as the barcode has been read.
        _wipe_upload(document, image_buffer)

    if scan['status'] == 'not_found':
        session.update(status='scan_failed', error='We couldn’t read the photo. Please try again.')
        return jsonify({'status': session['status'], 'error': session['error']}), 422
    if scan['status'] == 'wrong_barcode':
        session.update(status='wrong_barcode', error='We couldn’t read your driver’s licence. Please try again.')
        return jsonify({'status': session['status'], 'error': session['error']}), 422
    if scan['status'] == 'unsupported':
        session.update(status='unsupported', error='A PDF417 barcode was read, but it does not contain a supported AAMVA date of birth.')
        return jsonify({'status': session['status'], 'error': session['error']}), 422

    proof_user_id = secrets.token_hex(8)
    proof_nonce = zkp_util.generate_secure_nonce()
    birth_date = scan['identity']['birth_date']
    scan = None  # the decoded barcode is not needed after the age decision
    proof = zkp_util.create_zkp(proof_user_id, birth_date, proof_nonce, ISSUER_PRIVATE_PEM)
    birth_date = None
    if proof is None:
        session.update(status='underage', error=None)
        return jsonify({'status': 'underage'}), 403

    # proof_user_id and proof_nonce stay server-side so the credential can be
    # re-verified when the telemetry session starts.
    session.update(status='verified', proof=proof, error=None,
                   proof_user_id=proof_user_id, proof_nonce=proof_nonce,
                   telemetry_user_id=None, starts=0)
    return jsonify({'status': 'verified', 'proof': proof})


@app.route('/api/session/start', methods=['POST'])
def start_session():
    """Open a telemetry session from a completed phone verification.

    The request body must contain ``verification_session_id``: the ID of a
    verification session whose document upload already produced a credential.
    The credential is re-verified against the issuer key, any earlier
    telemetry session from the same verification is replaced, and fresh
    session credentials are issued. The new session starts in enrolment.

    :return: JSON session credentials and credential, or 403 when the
        verification is missing, expired, retired, or not verified.
    :rtype: tuple[flask.Response, int]
    """
    data = request.get_json(silent=True)
    verification_id = data.get('verification_session_id') if isinstance(data, dict) else None
    account = _auth_user_from_request()
    if account is None and 'Authorization' in request.headers:
        return jsonify({'error': 'Please sign in again.'}), 401
    account_id = account['id'] if account is not None else None

    # Prefer the FL population when the FL server is up; otherwise the base file.
    # On-device scoring still runs in the browser either way.
    population, threshold, fl_round = _fetch_population_fl_bundle()

    # Check, replace and insert in one locked step, so two concurrent starts
    # (React StrictMode) can never leave two live sessions.
    with _sessions_lock:
        verification = _verification_session(verification_id) if isinstance(verification_id, str) else None
        if not verification or verification['status'] != 'verified' or verification.get('account_id') != account_id:
            return jsonify({"error": "Age verification required."}), 403
        if (verification.get('starts', 0) >= MAX_STARTS_PER_VERIFICATION
                or not _credential_is_valid(verification)):
            # Retire it so the client's status poll gets 404 and shows a new
            # QR code, instead of looping on a "verified" status it can't use.
            verification_sessions.pop(verification_id, None)
            return jsonify({"error": "Age verification required."}), 403

        # One verification -> one live telemetry session at a time.
        previous = active_sessions.pop(verification.get('telemetry_user_id'), None)
        user_id = secrets.token_hex(16)
        hmac_secret = secrets.token_hex(16)
        verification['telemetry_user_id'] = user_id
        verification['starts'] = verification.get('starts', 0) + 1
        zkp_proof = verification['proof']
        active_sessions[user_id] = _new_telemetry_session(
            verification_id, hmac_secret, population, threshold, fl_round
        )
        active_sessions[user_id]["account_id"] = account_id

    if previous is not None:
        with previous["lock"]:
            _wipe_session(previous)

    response = {
        "message": "Session started successfully.",
        "user_id": user_id,
        "hmac_secret": hmac_secret,
        "zkp_proof": zkp_proof,
        "fl_round": fl_round,
    }
    if account is not None:
        response.update(
            profile_key=f"{account_id}:{account['created_at']}",
            population=population,
            alert_threshold=threshold,
            enrollment_bets=cfg.OWNER_ENROLMENT_BETS,
        )
    return jsonify(response), 200


def _number(value, allow_none=False):
    """Return ``value`` as a finite float, ``None`` if allowed, or raise ValueError."""
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError
    return float(value)


def _parse_action(data):
    """Validate an action body; return (timestamp, message for the model, is_bet).

    Click: ``{"target": "tile_7", "hold_ms": 92, "approach_ms": 640}``; either
    timing may be null. Bet: ``{"bet": 15.4, "balance": 1000}``.
    """
    timestamp = _number(data.get('timestamp'))
    if 'bet' in data:
        return timestamp, {"bet": _number(data.get('bet')), "balance": _number(data.get('balance'))}, True
    target = data.get('target')
    if not isinstance(target, str) or not target or len(target) > 64:
        raise ValueError
    message = {
        "target": target,
        "hold_ms": _number(data.get('hold_ms'), allow_none=True),
        "approach_ms": _number(data.get('approach_ms'), allow_none=True),
    }
    return timestamp, message, False


def _record_action(session, timestamp, message, is_bet):
    """Feed one action to enrolment or, once enrolled, to the owner detector.

    Caller must hold the session's lock.
    """
    if is_bet and session["owner"] is None:
        if session["visit_has_bet"]:
            # This bet starts a new round; the previous round is finished.
            session["visits"].append([])
            finished = session["visits"][:-1]
            measured = sum(len(visit) for visit in finished)
            if len(finished) >= ENROLL_VISITS and measured >= ENROLL_MIN_MEASUREMENTS:
                profile = owner_profile.build_profile(finished)
                session["enrolled_profile"] = profile
                session["owner"] = owner_profile.OwnerSession.for_owner(
                    profile,
                    session.get("population") or POPULATION,
                    threshold=session.get("threshold"),
                )
                # Only the summary profile is needed from here on.
                for visit in session["visits"]:
                    visit.clear()
                session["visits"] = None
        session["visit_has_bet"] = True

    observations = owner_profile.to_observations(message)

    if session["owner"] is None:
        visit = session["visits"][-1]
        for channel, value in observations:
            if session["enrolled_measurements"] < ENROLL_MAX_MEASUREMENTS:
                visit.append((timestamp, channel, value))
                session["enrolled_measurements"] += 1
        return

    for channel, value in observations:
        score = session["owner"].update(channel, value)
        if score is not None:
            session["max_score"] = max(float(session.get("max_score") or 0.0), float(score))


@app.route('/api/telemetry/action', methods=['POST'])
def submit_action():
    """Check one signed click or bet, then enrol it or score it against the owner.

    The body is a JSON object with ``user_id`` and ``timestamp`` (ms, strictly
    increasing per session) plus either click fields (``target``, ``hold_ms``,
    ``approach_ms``) or bet fields (``bet``, ``balance``). The header
    ``X-Telemetry-Signature`` carries HMAC-SHA256(hmac_secret, raw body) in hex.

    :return: JSON pass/stop decision and HTTP status code.
    :rtype: tuple[flask.Response, int]
    """
    body = request.get_data(cache=True)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict):
        return jsonify({"message": "stop", "reason": "Malformed telemetry message."}), 400

    user_id = data.get('user_id')
    session = active_sessions.get(user_id) if isinstance(user_id, str) else None
    lock = session.get("lock") if session is not None else None
    if lock is None:
        return jsonify({"message": "stop", "reason": "Invalid session"}), 401

    with lock:
        if session.get("status") is None:
            return jsonify({"message": "stop", "reason": "Invalid session"}), 401  # ended meanwhile
        if session.get("account_id") is not None:
            return jsonify({"message": "stop", "reason": "This session is monitored on the device."}), 409
        # After a stop the client must verify the licence again; the session
        # stays only so /api/session/end can still close it cleanly.
        if session["status"] == "stopped":
            return jsonify({"message": "stop", "reason": f"Session stopped. {STOP_GUIDANCE}"}), 403

        signature = request.headers.get(SIGNATURE_HEADER, '')
        expected = hmac.new(session["hmac_secret"].encode('utf-8'), body, hashlib.sha256).hexdigest()
        if not signature.isascii() or not hmac.compare_digest(expected, signature.lower()):
            return jsonify({"message": "stop", "reason": "Signature mismatch"}), 403

        try:
            timestamp, message, is_bet = _parse_action(data)
        except ValueError:
            return jsonify({"message": "stop", "reason": "Malformed telemetry message."}), 400
        if session["last_ts"] is not None and timestamp <= session["last_ts"]:
            return jsonify({"message": "stop", "reason": "Replay attack or negative time delta."}), 403
        session["last_ts"] = timestamp

        _record_action(session, timestamp, message, is_bet)
        owner = session["owner"]
        if owner is None:
            return jsonify({"message": "pass", "phase": "learning"}), 200
        if not owner.alert:
            return jsonify({"message": "pass", "phase": "monitoring",
                            "score": round(owner.score, 4)}), 200

        final_score = owner.score
        session["status"] = "stopped"
        session["owner"] = None

    with _sessions_lock:
        _retire_verification(session, user_id)
    return jsonify({
        "message": "stop",
        "reason": f"{HANDOFF_REASON} {STOP_GUIDANCE}",
        "score": round(final_score, 4),
    }), 403


def _end_request_is_authentic(session, data):
    """Check the optional end-of-session signature.

    Signature: HMAC-SHA256(hmac_secret, f"end:{user_id}|ts:{timestamp}").
    Unsigned requests are accepted until REQUIRE_SIGNED_SESSION_END is on.
    """
    signature = data.get('signature')
    if session.get('account_id') is not None:
        reverify = data.get('reverify')
        if type(reverify) is not bool or not isinstance(signature, str) or not signature.isascii():
            return False
        expected = hmac.new(session['hmac_secret'].encode(),
                            f"owner:session-end:{data['user_id']}:{int(reverify)}".encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)
    if signature is None:
        return not REQUIRE_SIGNED_SESSION_END
    timestamp = data.get('timestamp')
    if not isinstance(signature, str) or not signature.isascii() or timestamp is None:
        return False
    try:
        if session.get("last_ts") is not None and timestamp < session["last_ts"]:
            return False  # older than the last telemetry message: a replay
    except TypeError:
        return False
    expected = hmac.new(
        session["hmac_secret"].encode('utf-8'),
        f"end:{data.get('user_id')}|ts:{timestamp}".encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


@app.route('/api/session/end', methods=['POST'])
def end_session():
    """Wipe a telemetry session, including its enrolment data and owner profile.

    The verification is kept until its TTL so a page reload can start a new
    session (the client ends its session on every pagehide). Only a detector
    stop retires the verification.

    :return: JSON termination confirmation and HTTP status code.
    :rtype: tuple[flask.Response, int]
    """
    # force=True also accepts a JSON body sent as text/plain (navigator.sendBeacon).
    data = request.get_json(force=True, silent=True)
    user_id = data.get('user_id') if isinstance(data, dict) else None

    with _sessions_lock:
        session = active_sessions.get(user_id) if isinstance(user_id, str) else None
        if session is None or not _end_request_is_authentic(session, data):
            return jsonify({"error": "Session not found."}), 404
        if session.get("account_id") is not None and data["reverify"]:
            _retire_verification(session, user_id)
        del active_sessions[user_id]

    fl_status = {"status": "skipped_unverified_or_empty"}
    with session["lock"]:
        # Legacy unsigned sessions: server-built enrolment profile.
        if (
            session.get("account_id") is None
            and session.get("status") != "stopped"
            and session.get("enrolled_profile")
        ):
            fl_status = _submit_population_fl(
                session["enrolled_profile"],
                max_score=session.get("max_score"),
            )
        # Signed-in on-device path: browser may attach a saved owner profile on a
        # normal end (not a handoff re-verify). Privatize + submit best-effort.
        elif (
            session.get("account_id") is not None
            and isinstance(data, dict)
            and data.get("reverify") is False
        ):
            raw_profile = data.get("profile")
            if isinstance(raw_profile, dict):
                try:
                    profile = profile_from_jsonable(raw_profile)
                    if profile:
                        fl_status = _submit_population_fl(profile)
                except Exception:
                    fl_status = {"status": "fl_profile_rejected"}
        _wipe_session(session)
    return jsonify({
        "message": "Session successfully wiped and terminated.",
        "federated_update": fl_status,
    }), 200


if __name__ == '__main__':
    app.run(port=APP_SERVER_PORT, debug=True)