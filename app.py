"""Flask application server for identity verification, ZKP issuance, and session monitoring.

Coordinates document verification sessions, session lifecycle endpoints, and
owner-profile scoring of signed clicks and bets. (The cursor CNN and federated
learning that used to run here are archived in ``old code/cnn``.)
"""

from pathlib import Path
import sys
from flask import Flask, request, jsonify
import hmac
import hashlib
import json
import math
import secrets
from threading import Lock
import time

_PROJECT_ROOT = str(Path(__file__).resolve().parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from zkp import user_identaty_util, zkp_util
import auth_db
from modelVF import configs as cfg
from modelVF.inference.owner_profile import OwnerSession, build_profile, load_population, to_observations

app = Flask(__name__)

OWNER_POPULATION = load_population()
OWNER_ALERT_REASON = "Play no longer matches the player at the start of this session."

active_sessions = {}
verification_sessions = {}
auth_tokens = {}
sessions_lock = Lock()


def _auth_user():
    scheme, _, token = request.headers.get('Authorization', '').partition(' ')
    return auth_tokens.get(token) if scheme.lower() == 'bearer' else None


@app.post('/api/auth/register', defaults={'action': 'register'})
@app.post('/api/auth/login', defaults={'action': 'login'})
def authenticate(action):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'Username and password are required.'}), 400
    username, password = data.get('username'), data.get('password')
    if not isinstance(username, str) or not isinstance(password, str):
        return jsonify({'error': 'Username and password are required.'}), 400

    auth_db.init_db()
    if action == 'register':
        try:
            user = auth_db.create_user(username, password)
        except ValueError as exc:
            status = 409 if 'already taken' in str(exc) else 400
            return jsonify({'error': str(exc)}), status
    else:
        user = auth_db.verify_user(username, password)
        if user is None:
            return jsonify({'error': 'Incorrect username or password.'}), 401

    token = secrets.token_urlsafe(24)
    auth_tokens[token] = user
    return jsonify(token=token, username=user['username']), 201 if action == 'register' else 200


@app.post('/api/auth/logout')
def logout():
    if _auth_user() is not None:
        auth_tokens.pop(request.headers['Authorization'].partition(' ')[2], None)
    return '', 204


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


@app.route('/api/verification/sessions', methods=['POST'])
def create_verification_session():
    """Create a new document verification session with a finite TTL.

    :return: JSON containing ``session_id`` and ``expires_in`` with HTTP 201.
    :rtype: tuple[flask.Response, int]
    """
    account = _auth_user()
    if account is None and 'Authorization' in request.headers:
        return jsonify({'error': 'Please sign in again.'}), 401
    session_id = secrets.token_urlsafe(24)
    verification_sessions[session_id] = {
        'status': 'waiting_for_photo',
        'expires_at': time.time() + cfg.VERIFICATION_TTL_SECONDS,
        'proof': None,
        'error': None,
        'account_id': account['id'] if account is not None else None,
    }
    return jsonify({'session_id': session_id, 'expires_in': cfg.VERIFICATION_TTL_SECONDS}), 201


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
    """Validate an uploaded ID image, generate a ZKP for legal adults, and wipe image bytes.

    :param session_id: Verification session identifier.
    :type session_id: str
    :return: JSON verification result and HTTP status code.
    :rtype: tuple[flask.Response, int]
    """
    session = _verification_session(session_id)
    if not session:
        return jsonify({'error': 'Verification session expired or was not found.'}), 404
    if session['status'] in cfg.FINISHED_VERIFICATION_STATUSES:
        return jsonify({'error': 'This verification session is already processing or finished.'}), 409

    document = request.files.get('document')
    if not document or not document.filename:
        session.update(status='scan_failed', error='Take or choose a photo of the back of your driver’s licence.')
        return jsonify({'status': session['status'], 'error': session['error']}), 400
    if document.mimetype not in cfg.ALLOWED_DOC_MIMETYPES:
        session.update(status='scan_failed', error='Use a JPEG, PNG, or WebP image.')
        return jsonify({'status': session['status'], 'error': session['error']}), 400

    image_bytes = document.read(cfg.MAX_DOCUMENT_BYTES + 1)
    if len(image_bytes) > cfg.MAX_DOCUMENT_BYTES:
        session.update(status='scan_failed', error='The image must be 10 MB or smaller.')
        return jsonify({'status': session['status'], 'error': session['error']}), 413

    session.update(status='processing', error=None)
    try:
        scan = user_identaty_util.extract_identity_from_image(image_bytes)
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
        # Discard raw document bytes immediately after extraction
        image_bytes = b''

    if scan['status'] == 'not_found':
        session.update(status='scan_failed', error='We couldn’t read the photo. Please try again.')
        return jsonify({'status': session['status'], 'error': session['error']}), 422
    if scan['status'] == 'wrong_barcode':
        session.update(status='wrong_barcode', error='We couldn’t read your driver’s licence. Please try again.')
        return jsonify({'status': session['status'], 'error': session['error']}), 422
    if scan['status'] == 'unsupported':
        session.update(status='unsupported', error='A PDF417 barcode was read, but it does not contain a supported AAMVA date of birth.')
        return jsonify({'status': session['status'], 'error': session['error']}), 422

    user_id = secrets.token_hex(8)
    private_key, _ = zkp_util.generate_keypair()
    proof = zkp_util.create_zkp(user_id, scan['identity']['birth_date'], zkp_util.generate_secure_nonce(), private_key)
    if proof is None:
        session.update(status='underage', error=None)
        return jsonify({'status': 'underage'}), 403

    session.update(status='verified', proof=proof, error=None)
    return jsonify({'status': 'verified', 'proof': proof})


@app.route('/api/session/start', methods=['POST'])
def start_session():
    """Open a telemetry session from a completed phone verification.

    The request body must contain ``verification_session_id``: the ID of a
    verification session whose document upload already produced a ZKP. That
    proof is reused and fresh session credentials are issued.

    :return: JSON session credentials and ZKP proof, or 403 when the
        verification is missing, expired, or not verified.
    :rtype: tuple[flask.Response, int]
    """
    data = request.get_json(silent=True)
    verification_id = data.get('verification_session_id') if isinstance(data, dict) else None
    account = _auth_user()
    if account is None and 'Authorization' in request.headers:
        return jsonify({'error': 'Please sign in again.'}), 401
    account_id = account['id'] if account is not None else None

    with sessions_lock:
        verification = _verification_session(verification_id) if isinstance(verification_id, str) else None
        if not verification or verification['status'] != 'verified' or verification.get('account_id') != account_id:
            return jsonify({'error': 'Age verification required.'}), 403

        user_id = secrets.token_hex(16)
        hmac_secret = secrets.token_hex(16)
        session = active_sessions[user_id] = {
            'status': 'verified',
            'hmac_secret': hmac_secret,
            'verification_id': verification_id,
            'account_id': account_id,
        }
        if account is None:
            session.update(owner_seq=0, owner_learning=[], owner_bets=0, owner_scorer=None)

    response = {
        'message': 'Session started successfully.',
        'user_id': user_id,
        'hmac_secret': hmac_secret,
        'zkp_proof': verification['proof'],
    }
    if account is not None:
        response.update(
            profile_key=f"{account_id}:{account['created_at']}",
            population=OWNER_POPULATION,
            alert_threshold=cfg.OWNER_ALERT_THRESHOLD,
            enrollment_bets=cfg.OWNER_ENROLMENT_BETS,
        )
    return jsonify(response), 200


@app.route('/api/telemetry/owner', methods=['POST'])
def submit_owner_action():
    """Score one signed click or bet with the owner-profile model.

    The first ``OWNER_ENROLMENT_BETS`` bets (and the clicks around them) are taken
    as the owner; every later action is compared with that profile.

    :return: JSON pass/stop decision and HTTP status code.
    :rtype: tuple[flask.Response, int]
    """
    data = request.get_json(silent=True) or {}
    session = active_sessions.get(data.get('user_id'))
    if session is None:
        return jsonify({"message": "stop", "reason": "Invalid session"}), 401
    if session.get('account_id') is not None:
        return jsonify({"message": "stop", "reason": "This session is monitored on the device."}), 409

    payload, signature = data.get('payload'), data.get('signature')
    if not isinstance(payload, str) or not isinstance(signature, str):
        return jsonify({"message": "stop", "reason": "Malformed action."}), 400
    expected_sig = hmac.new(
        session["hmac_secret"].encode('utf-8'),
        f"owner:{payload}".encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected_sig, signature):
        return jsonify({"message": "stop", "reason": "Signature mismatch"}), 403

    try:
        message = json.loads(payload)
        seq = message['seq']
        measurements = [(c, v) for c, v in to_observations(message) if math.isfinite(v)]
    except (ValueError, TypeError, KeyError):
        return jsonify({"message": "stop", "reason": "Malformed action."}), 400
    if type(seq) is not int or seq <= session["owner_seq"]:
        return jsonify({"message": "stop", "reason": "Replayed or out-of-order action."}), 403
    session["owner_seq"] = seq

    scorer = session["owner_scorer"]
    if scorer is None:
        session["owner_learning"].extend(measurements)
        if any(channel == "wager" for channel, _ in measurements):
            session["owner_bets"] += 1
        if session["owner_bets"] >= cfg.OWNER_ENROLMENT_BETS:
            profile = build_profile([[(0, c, v) for c, v in session["owner_learning"]]])
            session["owner_scorer"] = OwnerSession.for_owner(profile, OWNER_POPULATION)
            session["owner_learning"] = []
        return jsonify({"message": "pass", "owner": "learning"}), 200

    for channel, value in measurements:
        scorer.update(channel, value)
    if scorer.alert:
        return jsonify({
            "message": "stop",
            "reason": OWNER_ALERT_REASON,
            "owner_score": round(scorer.score, 3),
        }), 403
    return jsonify({"message": "pass", "owner": "checking"}), 200


@app.route('/api/session/end', methods=['POST'])
def end_session():
    """Wipe the session's memory, including the owner profile learned in it.

    :return: JSON termination confirmation and HTTP status code.
    :rtype: tuple[flask.Response, int]
    """
    data = request.get_json(force=True, silent=True)
    user_id = data.get('user_id') if isinstance(data, dict) else None
    with sessions_lock:
        session = active_sessions.get(user_id) if isinstance(user_id, str) else None
        if session is None:
            return jsonify({'error': 'Session not found.'}), 404
        if session['account_id'] is not None:
            reverify, signature = data.get('reverify'), data.get('signature')
            if type(reverify) is not bool or not isinstance(signature, str) or not signature.isascii():
                return jsonify({'error': 'Invalid session end request.'}), 403
            expected = hmac.new(session['hmac_secret'].encode(),
                                f'owner:session-end:{user_id}:{int(reverify)}'.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, signature):
                return jsonify({'error': 'Invalid session end request.'}), 403
            if reverify:
                verification_sessions.pop(session['verification_id'], None)
        del active_sessions[user_id]
        session.clear()
    return jsonify({'message': 'Session successfully wiped and terminated.'}), 200


if __name__ == '__main__':
    app.run(port=cfg.APP_SERVER_PORT, debug=True)
