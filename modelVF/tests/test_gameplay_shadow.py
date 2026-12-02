import hashlib
import hmac
import importlib.util
import json
import shutil
import subprocess
import time
import unittest
from unittest.mock import patch

import torch

from modelVF import configs as cfg
from modelVF.inference.combined_inference import CombinedScorer
from modelVF.inference.gameplay_alert_policy import GameplayAlertPolicy
from modelVF.inference.gameplay_shadow import GameplayShadowSession, submit_gameplay_sample
from modelVF.pre_training.gameplay_features import latest_gameplay_features, make_gameplay_features


def example_features():
    rows = [dict(gap_s=2, bet=10, balance_before=100, click_ms=80, misclick=0) for _ in range(24)]
    return latest_gameplay_features(rows)


def envelope(user_id, secret, step=24, features=None):
    payload = json.dumps({"step": step, "features": example_features() if features is None else features})
    signature = hmac.new(secret.encode(), f"gameplay:v1|{user_id}|{payload}".encode(), hashlib.sha256).hexdigest()
    return {"user_id": user_id, "payload": payload, "signature": signature}


class FixedScorer:
    def predict(self, *, gameplay_features):
        return {"gameplay_handoff_score": torch.tensor(0.8)}


class ShadowIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.monitor = GameplayShadowSession()
        self.sessions = {"unit-test-session": {"status": "verified", "hmac_secret": "test-key",
                                               "gameplay_shadow": self.monitor, "alert_strikes": 0,
                                               "dp_weight_delta": None, "feature_window": []}}
        self.scorer = FixedScorer()

    def submit(self, step=24, features=None):
        return submit_gameplay_sample(envelope("unit-test-session", "test-key", step, features), self.sessions, self.scorer)

    def test_session_policy_does_not_mutate_cursor_or_federated_state(self):
        for step in range(24, 24 + cfg.GAMEPLAY_ALERT_CONSECUTIVE_WINDOWS):
            result, status = self.submit(step)
            self.assertEqual(status, 200)
            self.assertEqual(result['mode'], 'shadow')
            self.assertEqual(result['shadow_alert'], step == 23 + cfg.GAMEPLAY_ALERT_CONSECUTIVE_WINDOWS)
        session = self.sessions['unit-test-session']
        self.assertEqual(session['alert_strikes'], 0)
        self.assertIsNone(session['dp_weight_delta'])
        self.assertEqual(session['feature_window'], [])
        self.assertEqual(session['status'], 'verified')

    def test_missing_actions_reset_policy_and_ending_session_clears_score(self):
        self.assertEqual(self.submit(24)[1], 200)
        result, status = self.submit(30)
        self.assertEqual(status, 200)
        self.assertFalse(result['shadow_alert'])
        self.monitor.close()
        self.assertIsNone(self.monitor.latest)
        self.assertEqual(self.submit(31)[1], 410)

    def test_request_validation_and_unavailable_scorer(self):
        sample = envelope('unit-test-session', 'test-key')
        self.assertEqual(submit_gameplay_sample(sample, self.sessions, None)[1], 503)
        self.assertEqual(submit_gameplay_sample(sample, {}, self.scorer)[1], 401)
        self.assertEqual(self.submit(features=[1, 2])[1], 400)
        self.assertEqual(self.submit(features=[float('nan')] * 15)[1], 400)
        self.assertIsNone(self.monitor.latest)
        self.assertEqual(self.submit()[1], 200)
        self.assertEqual(self.submit()[1], 409)

    def test_actual_gameplay_checkpoint_matches_standalone_prediction(self):
        scorer = CombinedScorer.from_checkpoints(gameplay_path=cfg.GAMEPLAY_CHECKPOINT_PATH)
        features = example_features()
        result, status = submit_gameplay_sample(envelope('unit-test-session', 'test-key', features=features), self.sessions, scorer)
        self.assertEqual(status, 200)
        self.assertAlmostEqual(result['gameplay_handoff_score'], scorer.gameplay.score_features(features).item())

    @unittest.skipUnless(shutil.which('node'), 'Node is needed for the browser/Python contract test')
    def test_browser_collector_transport_to_actual_python_scorer(self):
        # Node's standard HMAC implementation independently verifies the same
        # canonical serialization used by the browser signing module.
        javascript = """
import { createHmac } from 'node:crypto';
import { GameplayTelemetryCollector } from './frontend_ui/src/telemetry/gameplay-telemetry.ts';
import { GameplayShadowClient, canonicalGameplayPayload } from './frontend_ui/src/telemetry/gameplay-client.ts';
const c = new GameplayTelemetryCollector();
let request;
const client = new GameplayShadowClient('unit-test-session', p => createHmac('sha256', 'test-key').update(canonicalGameplayPayload('unit-test-session', p)).digest('hex'), () => {}, async (_url, init) => {
  request = JSON.parse(init.body);
  return Response.json({mode:'shadow', step:24, gameplay_handoff_score:0.1, shadow_alert:false});
});
for (let i=0; i<=24; i++) {
  const s=c.recordBet(i*2000, 10, 100, {durationMs:80, misclick:false});
  if(s) client.enqueue(s);
}
console.log(JSON.stringify(request));
client.close();
"""
        process = subprocess.run(['node', '--input-type=module', '-'], input=javascript, text=True,
                                 cwd=cfg.PROJECT_ROOT_DIR, capture_output=True, check=True, timeout=15)
        message = json.loads(process.stdout)
        scorer = CombinedScorer.from_checkpoints(gameplay_path=cfg.GAMEPLAY_CHECKPOINT_PATH)
        result, status = submit_gameplay_sample(message, self.sessions, scorer)
        self.assertEqual(status, 200)
        self.assertAlmostEqual(result['gameplay_handoff_score'], scorer.gameplay.score_features(example_features()).item(), places=6)

    @unittest.skipUnless(shutil.which('node'), 'Node is needed for the cross-process integration test')
    def test_full_browser_session_receives_real_model_responses(self):
        """Exercise real collection, queueing, scoring and response handling over IPC.

        HTTP is replaced by a bidirectional pipe so this test also works in
        environments without Flask or permission to bind local sockets.
        """
        rows = []
        for i in range(1, 71):
            rows.append({
                'step': i, 'gap_s': 1.5 + (i % 7) * 0.3,
                'bet': 5 + (i % 6) * 2, 'balance_before': 100 + (i % 5) * 10,
                'click_ms': 60 + (i % 9) * 8, 'misclick': int(i % 13 == 0),
            })
        expected_windows = make_gameplay_features(rows)
        scorer = CombinedScorer.from_checkpoints(gameplay_path=cfg.GAMEPLAY_CHECKPOINT_PATH)
        expected_policy = GameplayAlertPolicy()
        javascript = """
import { createHmac } from 'node:crypto';
import { createInterface } from 'node:readline';
import { GameplayTelemetryCollector } from './frontend_ui/src/telemetry/gameplay-telemetry.ts';
import { GameplayShadowClient, canonicalGameplayPayload } from './frontend_ui/src/telemetry/gameplay-client.ts';
const lines = createInterface({ input: process.stdin, terminal: false });
const reader = lines[Symbol.asyncIterator]();
const rows = JSON.parse((await reader.next()).value);
const c = new GameplayTelemetryCollector();
let receive;
const client = new GameplayShadowClient('unit-test-session',
  p => createHmac('sha256', 'test-key').update(canonicalGameplayPayload('unit-test-session', p)).digest('hex'),
  result => receive(result),
  async (_url, init) => {
    console.log(JSON.stringify({kind:'request', envelope:JSON.parse(init.body)}));
    const { value, done } = await reader.next();
    if (done) throw new Error('Backend response missing');
    const response = JSON.parse(value);
    return Response.json(response.body, {status:response.status});
  });
let now = 0;
c.recordBet(now, 10, 100, {durationMs:80, misclick:false});
try {
  for (const row of rows) {
    now += row.gap_s * 1000;
    const sample = c.recordBet(now, row.bet, row.balance_before, {durationMs:row.click_ms, misclick:row.misclick===1});
    if (!sample) continue;
    let timer;
    const response = new Promise((resolve,reject) => {
      receive=resolve;
      timer=setTimeout(()=>reject(new Error('Gameplay result not received')), 4000);
    });
    client.enqueue(sample);
    try { console.log(JSON.stringify({kind:'received', result:await response})); }
    finally { clearTimeout(timer); }
  }
  console.log(JSON.stringify({kind:'done'}));
} finally { client.close(); lines.close(); }
"""
        received = []
        requests = 0
        last_response = None
        process = subprocess.Popen(['node', '--input-type=module', '-e', javascript], cwd=cfg.PROJECT_ROOT_DIR,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, bufsize=1)
        try:
            process.stdin.write(json.dumps(rows) + '\n')
            process.stdin.flush()
            for line in process.stdout:
                message = json.loads(line)
                if message['kind'] == 'request':
                    step, vector = expected_windows[requests]
                    payload = json.loads(message['envelope']['payload'])
                    self.assertEqual(payload['step'], step)
                    torch.testing.assert_close(torch.tensor(payload['features']), torch.tensor(vector), rtol=1e-6, atol=1e-7)
                    expected_score = scorer.gameplay.score_features(vector).item()
                    expected_alert = expected_policy.observe(step, expected_score)
                    result, status = submit_gameplay_sample(message['envelope'], self.sessions, scorer)
                    self.assertEqual(status, 200)
                    self.assertAlmostEqual(result['gameplay_handoff_score'], expected_score, places=6)
                    self.assertEqual(result['shadow_alert'], expected_alert)
                    last_response = {key: result[key] for key in ('step', 'gameplay_handoff_score', 'shadow_alert')}
                    process.stdin.write(json.dumps({'status': status, 'body': result}) + '\n')
                    process.stdin.flush()
                    requests += 1
                elif message['kind'] == 'received':
                    self.assertEqual(message['result'], last_response)
                    received.append(message['result'])
                elif message['kind'] == 'done':
                    break
            process.stdin.close()
            self.assertEqual(process.wait(timeout=10), 0, process.stderr.read())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream and not stream.closed:
                    stream.close()
        self.assertEqual(requests, len(expected_windows))
        self.assertEqual(len(received), len(expected_windows))
        self.assertEqual(self.sessions['unit-test-session']['alert_strikes'], 0)
        self.assertIsNone(self.sessions['unit-test-session']['dp_weight_delta'])
        self.monitor.close()
        self.assertIsNone(self.monitor.latest)


_BACKEND_DEPS = all(importlib.util.find_spec(name) is not None for name in
                    ('flask', 'requests', 'cryptography', 'PIL', 'zxingcpp'))


@unittest.skipUnless(_BACKEND_DEPS, 'Full Flask runtime dependencies unavailable')
class FlaskGameplayIntegrationTests(unittest.TestCase):
    def test_verified_session_gameplay_and_cursor_end_to_end(self):
        import app as server
        server.active_sessions.clear()
        server.verification_sessions['test-verification'] = {
            'status': 'verified', 'expires_at': time.time() + 60, 'proof': {}, 'error': None,
        }
        try:
            with patch.object(server, 'GAMEPLAY_SCORER', CombinedScorer.from_checkpoints(gameplay_path=cfg.GAMEPLAY_CHECKPOINT_PATH)), \
                 patch.object(server, 'sync_from_fl_server', return_value=(server.ML_MODEL, server.ML_MEAN, server.ML_STD, -1)), \
                 patch.object(server, 'push_dp_delta_to_fl_server', return_value={'status': 'skipped'}):
                client = server.app.test_client()
                response = client.post('/api/session/start', json={'verification_session_id': 'test-verification'})
                self.assertEqual(response.status_code, 200)
                session = response.get_json()
                self.assertTrue(session['gameplay_shadow'])
                score = client.post('/api/telemetry/gameplay', json=envelope(session['user_id'], session['hmac_secret']))
                self.assertEqual(score.status_code, 200)
                self.assertEqual(score.get_json()['mode'], 'shadow')
                cursor_payload = 'x:100|y:100|ts:1000'
                sig = hmac.new(session['hmac_secret'].encode(), cursor_payload.encode(), hashlib.sha256).hexdigest()
                cursor = client.post('/api/telemetry/submit', json={'user_id': session['user_id'], 'x': 100,
                                     'y': 100, 'timestamp': 1000, 'width': 1920, 'height': 1080, 'signature': sig})
                self.assertEqual(cursor.get_json()['message'], 'pass')
                monitor = server.active_sessions[session['user_id']]['gameplay_shadow']
                self.assertEqual(client.post('/api/session/end', json={'user_id': session['user_id']}).status_code, 200)
                self.assertIsNone(monitor.latest)
        finally:
            server.active_sessions.clear()
            server.verification_sessions.pop('test-verification', None)


if __name__ == '__main__':
    unittest.main()
